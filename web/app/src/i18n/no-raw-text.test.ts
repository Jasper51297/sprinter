// @vitest-environment node
// No text a person reads is written outside the dictionaries: the app's source files (outside
// `i18n/` and the tests) hold no words in JSX text, in attributes people read or hear
// (aria-label, title, placeholder, alt, label, …), or in string literals placed directly in JSX.
// It also flags sentence-like string literals anywhere in the source (a capitalised word followed
// by two more words), which catch messages built outside JSX. A literal that is not for people
// (an id, a technical name) can be marked with a `// i18n-ignore` comment on the line above.
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

const SRC = new URL('..', import.meta.url).pathname;

/** Attributes whose value people read or hear. */
const READ_ATTRIBUTES = new Set([
  'aria-label',
  'aria-description',
  'aria-valuetext',
  'aria-roledescription',
  'title',
  'placeholder',
  'alt',
  'label',
  'legend',
  'hint',
  'text',
  'message',
  'description',
  'summary',
  'caption',
  'confirmLabel',
]);

const LETTER = /\p{L}/u;
/** "Leave at a time", "Sprinter could not…": a capitalised word, then two more words. */
const SENTENCE = /^[A-Z][a-z’']+(?:[ ,][A-Za-z’'.,:;()/-]+){2,}/;

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== 'i18n' && entry.name !== 'test') {
        out.push(...sourceFiles(path));
      }
    } else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
      out.push(path);
    }
  }
  return out;
}

function ignored(source: ts.SourceFile, node: ts.Node): boolean {
  const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line;
  const lines = source.text.split('\n');
  return [lines[line - 1] ?? '', lines[line] ?? ''].some((l) => l.includes('i18n-ignore'));
}

function isStringish(
  node: ts.Node,
): node is ts.StringLiteral | ts.NoSubstitutionTemplateLiteral | ts.TemplateExpression {
  return (
    ts.isStringLiteral(node) ||
    ts.isNoSubstitutionTemplateLiteral(node) ||
    ts.isTemplateExpression(node)
  );
}

function literalText(node: ts.Node): string {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
    return node.text;
  }
  if (ts.isTemplateExpression(node)) {
    return [node.head.text, ...node.templateSpans.map((s) => s.literal.text)].join(' ');
  }
  return '';
}

/** The literals an expression can evaluate to (through ?:, ??, || and parentheses). */
function literalsOf(node: ts.Expression): ts.Node[] {
  if (isStringish(node)) {
    return [node];
  }
  if (ts.isParenthesizedExpression(node)) {
    return literalsOf(node.expression);
  }
  if (ts.isConditionalExpression(node)) {
    return [...literalsOf(node.whenTrue), ...literalsOf(node.whenFalse)];
  }
  if (
    ts.isBinaryExpression(node) &&
    (node.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken ||
      node.operatorToken.kind === ts.SyntaxKind.BarBarToken ||
      node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)
  ) {
    return [...literalsOf(node.left), ...literalsOf(node.right)];
  }
  return [];
}

export function rawTexts(path: string, text: string): string[] {
  const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const report = (node: ts.Node, what: string): void => {
    if (!ignored(source, node)) {
      const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
      found.push(`${relative(SRC, path)}:${line}: ${what}`);
    }
  };
  const visit = (node: ts.Node): void => {
    if (ts.isJsxText(node) && LETTER.test(node.text)) {
      report(node, `JSX text "${node.text.trim()}"`);
    } else if (ts.isJsxAttribute(node) && READ_ATTRIBUTES.has(node.name.getText(source))) {
      const init = node.initializer;
      const values =
        init === undefined
          ? []
          : ts.isStringLiteral(init)
            ? [init]
            : ts.isJsxExpression(init) && init.expression !== undefined
              ? literalsOf(init.expression)
              : [];
      for (const v of values) {
        if (LETTER.test(literalText(v))) {
          report(v, `${node.name.getText(source)}="${literalText(v)}"`);
        }
      }
    } else if (
      ts.isJsxExpression(node) &&
      node.expression !== undefined &&
      (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))
    ) {
      for (const v of literalsOf(node.expression)) {
        if (LETTER.test(literalText(v))) {
          report(v, `JSX string "${literalText(v)}"`);
        }
      }
    } else if (isStringish(node) && SENTENCE.test(literalText(node).trim())) {
      report(node, `sentence "${literalText(node)}"`);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

describe('texts people read', () => {
  it('finds JSX text, read attributes, JSX strings and sentences', () => {
    const sample = [
      'const a = <p>Hello there</p>;',
      'const b = <input placeholder="Station name" aria-label={x ? "Yes" : "No"} />;',
      "const c = <p>{busy ? 'Searching…' : t('search.go')}</p>;",
      "const d = 'This is a sentence.';",
      "const e = <p className={x ? 'a b' : 'c'}>{' · '}</p>;",
      '// i18n-ignore',
      "const f = 'Content Type Header value';",
    ].join('\n');
    expect(rawTexts(join(SRC, 'sample.tsx'), sample)).toEqual([
      'sample.tsx:1: JSX text "Hello there"',
      'sample.tsx:2: placeholder="Station name"',
      'sample.tsx:2: aria-label="Yes"',
      'sample.tsx:2: aria-label="No"',
      'sample.tsx:3: JSX string "Searching…"',
      'sample.tsx:4: sentence "This is a sentence."',
    ]);
  });

  it('are all in the dictionaries', () => {
    const found = sourceFiles(SRC).flatMap((path) => rawTexts(path, readFileSync(path, 'utf8')));
    expect(found).toEqual([]);
  });
});
