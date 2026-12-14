// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  browserPasskeys,
  creationOptions,
  credentialJson,
  fromBase64url,
  passkeyErrorText,
  requestOptions,
  toBase64url,
  unsupportedText,
} from './passkey.ts';

const bytes = (...values: number[]): Uint8Array<ArrayBuffer> => new Uint8Array(values);

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('base64url', () => {
  it('round-trips bytes, with - and _ and without padding', () => {
    const data = bytes(0xfb, 0xff, 0xbf, 0x00, 0x01);
    expect(toBase64url(data)).toBe('-_-_AAE');
    expect([...fromBase64url('-_-_AAE')]).toEqual([...data]);
    expect(toBase64url(data.buffer)).toBe('-_-_AAE');
    expect([...fromBase64url('')]).toEqual([]);
  });

  it("carries the server's long signed challenges byte for byte", () => {
    for (const length of [32, 54, 97, 150]) {
      const challenge = Uint8Array.from({ length }, (_, i) => (i * 37 + length) % 256);
      const text = toBase64url(challenge);
      const options = creationOptions({ ...CREATION, challenge: text });
      expect([...(options.challenge as Uint8Array)]).toEqual([...challenge]);
      expect(toBase64url(options.challenge as Uint8Array)).toBe(text);
      const request = requestOptions({ challenge: text });
      expect([...(request.challenge as Uint8Array)]).toEqual([...challenge]);
    }
  });

  it('refuses text that is not base64url', () => {
    expect(() => fromBase64url('a+b/')).toThrow();
    expect(() => fromBase64url('a=')).toThrow();
  });
});

const CREATION = {
  challenge: 'AQID',
  rp: { id: 'localhost', name: 'Sprinter' },
  user: { id: 'BAUG', name: 'rider', displayName: 'rider' },
  pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
  timeout: 300000,
  excludeCredentials: [{ type: 'public-key', id: 'BwgJ' }],
  authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
  attestation: 'none',
};

describe('options from the server JSON, without the browser converters', () => {
  it('turns the challenge, user id and credential ids into bytes and keeps the rest', () => {
    const o = creationOptions(CREATION);
    expect([...(o.challenge as Uint8Array)]).toEqual([1, 2, 3]);
    expect([...(o.user.id as Uint8Array)]).toEqual([4, 5, 6]);
    expect([...(o.excludeCredentials?.[0]?.id as Uint8Array)]).toEqual([7, 8, 9]);
    expect(o.rp).toEqual({ id: 'localhost', name: 'Sprinter' });
    expect(o.authenticatorSelection).toEqual({
      residentKey: 'required',
      userVerification: 'required',
    });
    const r = requestOptions({
      challenge: 'AQID',
      rpId: 'localhost',
      allowCredentials: [{ type: 'public-key', id: 'BwgJ' }],
      userVerification: 'required',
    });
    expect([...(r.challenge as Uint8Array)]).toEqual([1, 2, 3]);
    expect([...(r.allowCredentials?.[0]?.id as Uint8Array)]).toEqual([7, 8, 9]);
    expect(r.userVerification).toBe('required');
  });

  it('refuses options without a challenge or user id', () => {
    expect(() => creationOptions({ ...CREATION, challenge: 1 })).toThrow();
    expect(() => creationOptions({ ...CREATION, user: {} })).toThrow();
    expect(() => requestOptions({})).toThrow();
    expect(() => requestOptions({ challenge: 'AQID', allowCredentials: [{}] })).toThrow();
  });

  it("uses the browser's converters where it has them", () => {
    const parseCreation = vi.fn(() => ({ marker: 'native' }));
    const parseRequest = vi.fn(() => ({ marker: 'native-request' }));
    vi.stubGlobal('PublicKeyCredential', {
      parseCreationOptionsFromJSON: parseCreation,
      parseRequestOptionsFromJSON: parseRequest,
    });
    expect(creationOptions(CREATION)).toEqual({ marker: 'native' });
    expect(requestOptions({ challenge: 'AQID' })).toEqual({ marker: 'native-request' });
    expect(parseCreation).toHaveBeenCalledWith(CREATION);
  });
});

describe('the credential as JSON', () => {
  it('uses toJSON() where the browser has it', () => {
    const json = { id: 'x', rawId: 'x', type: 'public-key', response: {} };
    expect(credentialJson({ toJSON: () => json } as unknown as PublicKeyCredential)).toEqual(json);
  });

  it('builds a registration answer', () => {
    const credential = {
      id: 'AQI',
      rawId: bytes(1, 2).buffer,
      type: 'public-key',
      authenticatorAttachment: 'platform',
      response: {
        clientDataJSON: bytes(3).buffer,
        attestationObject: bytes(4).buffer,
        getTransports: () => ['internal'],
      },
    } as unknown as PublicKeyCredential;
    expect(credentialJson(credential)).toEqual({
      id: 'AQI',
      rawId: 'AQI',
      type: 'public-key',
      authenticatorAttachment: 'platform',
      clientExtensionResults: {},
      response: { clientDataJSON: 'Aw', attestationObject: 'BA', transports: ['internal'] },
    });
  });

  it('builds a sign-in answer, with or without a user handle', () => {
    const credential = (userHandle: ArrayBuffer | null) =>
      ({
        id: 'AQI',
        rawId: bytes(1, 2).buffer,
        type: 'public-key',
        authenticatorAttachment: null,
        response: {
          clientDataJSON: bytes(3).buffer,
          authenticatorData: bytes(5).buffer,
          signature: bytes(6).buffer,
          userHandle,
        },
      }) as unknown as PublicKeyCredential;
    expect(credentialJson(credential(bytes(7).buffer))['response']).toEqual({
      clientDataJSON: 'Aw',
      authenticatorData: 'BQ',
      signature: 'Bg',
      userHandle: 'Bw',
    });
    expect(
      (credentialJson(credential(null))['response'] as Record<string, unknown>)['userHandle'],
    ).toBeNull();
  });
});

describe('passkey failures in plain words', () => {
  it.each([
    ['NotAllowedError', true, 'The passkey request was cancelled or timed out.'],
    ['AbortError', false, 'The passkey request was cancelled or timed out.'],
    ['InvalidStateError', true, 'This device already holds a passkey for this account.'],
    ['InvalidStateError', false, 'This passkey cannot be used here.'],
    [
      'SecurityError',
      false,
      'Passkeys do not work at this address. Open Sprinter at the address its server is set up for.',
    ],
    ['UnknownError', true, 'The passkey could not be made.'],
    ['UnknownError', false, 'The passkey could not be used.'],
  ])('%s (creating: %s)', (name, creating, text) => {
    expect(passkeyErrorText(new DOMException('detail', name), creating)).toBe(text);
  });

  it('a browser without passkeys says so, and asks the server nothing', async () => {
    vi.stubGlobal('PublicKeyCredential', undefined);
    const passkeys = browserPasskeys();
    expect(passkeys.supported()).toBe(false);
    await expect(passkeys.create(CREATION)).rejects.toMatchObject({
      kind: 'passkey',
      message: unsupportedText(),
    });
  });

  it('a cancelled dialog is a passkey failure; unreadable options are a bad response', async () => {
    vi.stubGlobal('PublicKeyCredential', function FakeCredential() {
      return undefined;
    });
    const create = vi.fn(() => Promise.reject(new DOMException('no', 'NotAllowedError')));
    vi.stubGlobal('navigator', { credentials: { create, get: create } });
    const passkeys = browserPasskeys();
    expect(passkeys.supported()).toBe(true);
    await expect(passkeys.create(CREATION)).rejects.toMatchObject({
      kind: 'passkey',
      message: 'The passkey request was cancelled or timed out.',
    });
    await expect(passkeys.get({ nope: true })).rejects.toMatchObject({ kind: 'bad-response' });
    expect(create).toHaveBeenCalledTimes(1);
  });

  it('a credential comes back as JSON', async () => {
    class FakeCredential {
      id = 'AQI';
      rawId = bytes(1, 2).buffer;
      type = 'public-key';
      authenticatorAttachment = 'platform';
      response = {
        clientDataJSON: bytes(3).buffer,
        authenticatorData: bytes(5).buffer,
        signature: bytes(6).buffer,
        userHandle: null,
      };
    }
    vi.stubGlobal('PublicKeyCredential', FakeCredential);
    const get = vi.fn((options: unknown) => Promise.resolve(options && new FakeCredential()));
    vi.stubGlobal('navigator', { credentials: { create: get, get } });
    const json = await browserPasskeys().get({ challenge: 'AQID' });
    expect(json['rawId']).toBe('AQI');
    const arg = get.mock.calls[0]?.[0] as { publicKey: PublicKeyCredentialRequestOptions };
    expect([...(arg.publicKey.challenge as Uint8Array)]).toEqual([1, 2, 3]);
  });
});
