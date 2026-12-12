import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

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
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: 'never render raw HTML: React escapes data only when it renders text',
        },
        {
          selector: "MemberExpression[property.name='innerHTML']",
          message: 'never write raw HTML into the DOM',
        },
      ],
      'no-restricted-properties': [
        'error',
        {
          object: 'navigator',
          property: 'geolocation',
          message: 'Sprinter does not use location',
        },
      ],
    },
  },
);
