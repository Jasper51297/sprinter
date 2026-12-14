import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

/** React escapes everything it renders as text; raw HTML would bypass that. */
const NO_RAW_HTML = [
  {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: 'never render raw HTML: React escapes data only when it renders text',
  },
  {
    selector: "MemberExpression[property.name='innerHTML']",
    message: 'never write raw HTML into the DOM',
  },
];

/** The phone's position is asked for in one module only, however it is reached (decision D26). */
const NO_POSITION = [
  {
    selector:
      "MemberExpression[property.name='geolocation'], MemberExpression[property.value='geolocation']",
    message: 'the position is used only in app/src/domain/location.ts, on the phone (decision D26)',
  },
];

export default tseslint.config(
  {
    ignores: [
      'node_modules',
      'coverage',
      'dist',
      'contracts/src/generated',
      'app/dist',
      'app/dev-dist',
      'app/playwright-report',
      'app/test-results',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.strict,
  {
    // Tests may assert presence with `!` and build fixtures freely.
    files: ['**/*.test.ts', '**/*.test.tsx'],
    rules: {
      '@typescript-eslint/no-non-null-assertion': 'off',
      '@typescript-eslint/no-dynamic-delete': 'off',
    },
  },
  {
    // The PWA: React hooks rules, and no way to render raw HTML (React escapes everything else).
    files: ['app/src/**/*.ts', 'app/src/**/*.tsx'],
    ...reactHooks.configs.flat.recommended,
    rules: {
      ...reactHooks.configs.flat.recommended.rules,
      'no-restricted-syntax': ['error', ...NO_RAW_HTML, ...NO_POSITION],
    },
  },
  {
    // The one module that asks for the phone's position; it never stores or sends it.
    files: ['app/src/domain/location.ts'],
    rules: { 'no-restricted-syntax': ['error', ...NO_RAW_HTML] },
  },
);
