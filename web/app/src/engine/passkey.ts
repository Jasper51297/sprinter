/**
 * Passkeys in the browser: `navigator.credentials.create()` to make one, `.get()` to use one.
 *
 * The server sends WebAuthn options as JSON (binary values as base64url text) and expects the
 * credential back as JSON (`PublicKeyCredential.toJSON()`). The browser's own converters
 * (`PublicKeyCredential.parseCreationOptionsFromJSON`, `parseRequestOptionsFromJSON` and
 * `credential.toJSON()`) are used where the browser has them; otherwise the few binary fields
 * WebAuthn defines (challenge, user id, credential ids; and in the answer the raw id, client
 * data, attestation object, authenticator data, signature and user handle) are converted here.
 *
 * Every failure is an `ApiFailure` of kind `passkey` with a message for people, in the active
 * language. Nothing about the credential is logged.
 */
import type { JsonValue, PasskeyOptions } from '@sprinter/contracts';
import { t } from '../i18n/index.ts';
import { ApiFailure } from './http.ts';

/** A WebAuthn JSON object: options from the server, or a credential for it. */
export type WebAuthnJson = PasskeyOptions['publicKey'];

/** The passkey operations the app needs; tests give the screens their own. */
export interface Passkeys {
  /** False when this browser has no WebAuthn at all. */
  supported(): boolean;
  /** Make a new passkey from creation options; the answer is the credential's JSON form. */
  create(publicKey: WebAuthnJson): Promise<WebAuthnJson>;
  /** Use a passkey with request options; the answer is the credential's JSON form. */
  get(publicKey: WebAuthnJson): Promise<WebAuthnJson>;
}

/** Said where the browser has no passkeys at all. */
export const unsupportedText = (): string => t('auth.unsupported');

function passkeyFailure(message: () => string): ApiFailure {
  return new ApiFailure('passkey', message);
}

/** A failure of `create()`/`get()` as a message (the DOMException names WebAuthn defines). */
export function passkeyErrorText(error: unknown, creating: boolean): string {
  const name = error instanceof DOMException || error instanceof Error ? error.name : '';
  switch (name) {
    case 'NotAllowedError':
    case 'AbortError':
      return t('auth.passkey.cancelled');
    case 'InvalidStateError':
      return creating ? t('auth.passkey.alreadyHeld') : t('auth.passkey.notUsableHere');
    case 'SecurityError':
      return t('auth.passkey.wrongAddress');
    case 'NotSupportedError':
      return t('auth.passkey.notSupported');
    default:
      return creating ? t('auth.passkey.notMade') : t('auth.passkey.notUsed');
  }
}

// ---- base64url ------------------------------------------------------------------------------

export function fromBase64url(text: string): Uint8Array<ArrayBuffer> {
  if (!/^[A-Za-z0-9_-]*$/.test(text)) {
    throw new Error('not base64url');
  }
  const base64 = text.replace(/-/g, '+').replace(/_/g, '/');
  const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export function toBase64url(data: ArrayBuffer | ArrayBufferView): string {
  const bytes =
    data instanceof ArrayBuffer
      ? new Uint8Array(data)
      : new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  let binary = '';
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

// ---- options from JSON ------------------------------------------------------------------------

const isObject = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/** Credential descriptors with their ids as bytes. */
function descriptors(v: unknown): PublicKeyCredentialDescriptor[] | undefined {
  if (v === undefined || v === null) {
    return undefined;
  }
  if (!Array.isArray(v)) {
    throw new Error('credential list');
  }
  return v.map((d) => {
    if (!isObject(d) || typeof d['id'] !== 'string') {
      throw new Error('credential descriptor');
    }
    return {
      ...(d as object),
      type: 'public-key',
      id: fromBase64url(d['id']),
    } as PublicKeyCredentialDescriptor;
  });
}

export function creationOptions(json: WebAuthnJson): PublicKeyCredentialCreationOptions {
  const native = globalThis.PublicKeyCredential?.parseCreationOptionsFromJSON;
  if (typeof native === 'function') {
    return native.call(
      globalThis.PublicKeyCredential,
      json as unknown as PublicKeyCredentialCreationOptionsJSON,
    );
  }
  const user = json['user'];
  if (typeof json['challenge'] !== 'string' || !isObject(user) || typeof user['id'] !== 'string') {
    throw new Error('creation options');
  }
  const exclude = descriptors(json['excludeCredentials']);
  return {
    ...(json as object),
    challenge: fromBase64url(json['challenge']),
    user: { ...(user as object), id: fromBase64url(user['id']) },
    ...(exclude === undefined ? {} : { excludeCredentials: exclude }),
  } as unknown as PublicKeyCredentialCreationOptions;
}

export function requestOptions(json: WebAuthnJson): PublicKeyCredentialRequestOptions {
  const native = globalThis.PublicKeyCredential?.parseRequestOptionsFromJSON;
  if (typeof native === 'function') {
    return native.call(
      globalThis.PublicKeyCredential,
      json as unknown as PublicKeyCredentialRequestOptionsJSON,
    );
  }
  if (typeof json['challenge'] !== 'string') {
    throw new Error('request options');
  }
  const allow = descriptors(json['allowCredentials']);
  return {
    ...(json as object),
    challenge: fromBase64url(json['challenge']),
    ...(allow === undefined ? {} : { allowCredentials: allow }),
  } as unknown as PublicKeyCredentialRequestOptions;
}

// ---- the credential as JSON -------------------------------------------------------------------

/** The credential's JSON form, as `toJSON()` gives it (built here where the browser has no
 * `toJSON()`). Extension results are left empty: Sprinter asks for no extensions. */
export function credentialJson(credential: PublicKeyCredential): WebAuthnJson {
  if (typeof credential.toJSON === 'function') {
    return JSON.parse(JSON.stringify(credential.toJSON())) as WebAuthnJson;
  }
  const r = credential.response;
  const response: Record<string, JsonValue> = { clientDataJSON: toBase64url(r.clientDataJSON) };
  if ('attestationObject' in r) {
    const attestation = r as AuthenticatorAttestationResponse;
    response['attestationObject'] = toBase64url(attestation.attestationObject);
    if (typeof attestation.getTransports === 'function') {
      response['transports'] = attestation.getTransports();
    }
  } else {
    const assertion = r as AuthenticatorAssertionResponse;
    response['authenticatorData'] = toBase64url(assertion.authenticatorData);
    response['signature'] = toBase64url(assertion.signature);
    response['userHandle'] =
      assertion.userHandle === null ? null : toBase64url(assertion.userHandle);
  }
  return {
    id: credential.id,
    rawId: toBase64url(credential.rawId),
    type: credential.type,
    response,
    authenticatorAttachment: credential.authenticatorAttachment,
    clientExtensionResults: {},
  };
}

// ---- the browser's passkeys -------------------------------------------------------------------

/** Passkeys through `navigator.credentials`. */
export function browserPasskeys(): Passkeys {
  const supported = (): boolean =>
    typeof globalThis.PublicKeyCredential === 'function' &&
    typeof navigator !== 'undefined' &&
    typeof navigator.credentials?.create === 'function';

  async function run(
    creating: boolean,
    json: WebAuthnJson,
    call: (publicKey: never) => Promise<Credential | null>,
  ): Promise<WebAuthnJson> {
    if (!supported()) {
      throw passkeyFailure(unsupportedText);
    }
    let publicKey: PublicKeyCredentialCreationOptions | PublicKeyCredentialRequestOptions;
    try {
      publicKey = creating ? creationOptions(json) : requestOptions(json);
    } catch {
      throw new ApiFailure('bad-response', () => t('auth.passkey.badOptions'));
    }
    let credential: Credential | null;
    try {
      credential = await call(publicKey as never);
    } catch (error) {
      throw passkeyFailure(() => passkeyErrorText(error, creating));
    }
    if (credential === null || !(credential instanceof PublicKeyCredential)) {
      throw passkeyFailure(() => passkeyErrorText(null, creating));
    }
    return credentialJson(credential);
  }

  return {
    supported,
    create: (json) =>
      run(true, json, (publicKey: PublicKeyCredentialCreationOptions) =>
        navigator.credentials.create({ publicKey }),
      ),
    get: (json) =>
      run(false, json, (publicKey: PublicKeyCredentialRequestOptions) =>
        navigator.credentials.get({ publicKey }),
      ),
  };
}
