import { runInNewContext } from 'node:vm';
import ts from 'typescript';

export class DrawingError extends Error {
  constructor(public code: string, public path: string, message: string, public ids: string[] = []) {
    super(message);
  }
}

export interface DrawingModule {
  source: string;
  dependencies: Record<string, string>;
}

const vectorTypes = new Set(['text', 'rect', 'path', 'group', 'connector']);
const literal = (value: unknown) => JSON.stringify(JSON.stringify(value));
// Authored specifiers are relative paths, so this prefix belongs to the emitter.
const jsonDefaultPrefix = '\0';

function moduleFactory(path: string, { source, dependencies }: DrawingModule) {
  if (path.endsWith('.json')) {
    return `function(module) { module.exports = JSON.parse(${JSON.stringify(source)}); }`;
  }
  const { outputText, diagnostics } = ts.transpileModule(source, {
    // Force a consistent CommonJS output independent of the entry's extension.
    fileName: 'drawing.ts',
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    transformers: {
      before: [({ factory }) => file => factory.updateSourceFile(file, file.statements.flatMap(node => {
        // Keep CommonJS require and namespace imports on the raw JSON value.
        if ((!ts.isImportDeclaration(node) && !ts.isExportDeclaration(node)) ||
            !node.moduleSpecifier || !ts.isStringLiteralLike(node.moduleSpecifier) ||
            !dependencies[node.moduleSpecifier.text]?.endsWith('.json')) return [node];
        const specifier = factory.createStringLiteral(jsonDefaultPrefix + node.moduleSpecifier.text);
        if (ts.isImportDeclaration(node)) {
          const clause = node.importClause;
          const bindings = clause?.namedBindings;
          if (clause?.name && bindings && ts.isNamespaceImport(bindings)) {
            // The default and namespace in one declaration need different views.
            const defaultClause = factory.updateImportClause(clause, clause.isTypeOnly, clause.name, undefined);
            const namespaceClause = factory.createImportClause(clause.isTypeOnly, undefined, bindings);
            return [
              factory.updateImportDeclaration(node, node.modifiers, defaultClause, specifier, node.attributes),
              factory.createImportDeclaration(node.modifiers, namespaceClause, node.moduleSpecifier, node.attributes),
            ];
          }
          if (clause?.name || (bindings && ts.isNamedImports(bindings) && bindings.elements.some(
            item => (item.propertyName ?? item.name).text === 'default'))) {
            return [factory.updateImportDeclaration(node, node.modifiers, clause, specifier, node.attributes)];
          }
        } else if (node.exportClause && ts.isNamedExports(node.exportClause) && node.exportClause.elements.some(
          item => (item.propertyName ?? item.name).text === 'default')) {
          return [factory.updateExportDeclaration(node, node.modifiers, node.isTypeOnly, node.exportClause, specifier, node.attributes)];
        }
        return [node];
      }))],
    },
    reportDiagnostics: true,
  });
  const error = diagnostics?.find(item => item.category === ts.DiagnosticCategory.Error);
  if (error) throw new DrawingError('DRAWING_EXECUTION', path, ts.flattenDiagnosticMessageText(error.messageText, '\n'));
  return `function(module, exports, require) {\n${outputText}\n}`;
}

interface DrawingOwner {
  id: string;
  space: string;
  drawingPath?: string;
  assetPath?: string;
}

const isRelativeSpecifier = (specifier: string) => /^\.\.?\/[^\\\x00-\x1f]+(?![\s\S])/.test(specifier);

export function executeDrawings<T extends DrawingOwner>(
  owners: T[], modules: Map<string, DrawingModule>, acceptsSpecifier = isRelativeSpecifier,
) {
  for (const [path, module] of modules) {
    const specifiers = new Set(analyzeDrawing(path, module.source, acceptsSpecifier));
    for (const [specifier, target] of Object.entries(module.dependencies)) {
      if (!specifiers.has(specifier) || !modules.has(target)) {
        throw new DrawingError('DRAWING_EXECUTION', path, `Invalid frozen dependency: ${specifier}`);
      }
    }
    for (const specifier of specifiers) {
      if (!Object.hasOwn(module.dependencies, specifier)) {
        throw new DrawingError('DRAWING_EXECUTION', path, `Dependency absent from the frozen graph: ${specifier}`);
      }
    }
  }
  const factories = [...modules].map(([path, module]) =>
    `[${JSON.stringify(path)}, ${moduleFactory(path, module)}]`).join(',\n');
  const dependencies = [...modules].map(([path, module]) => [path, module.dependencies]);
  const loader = `
    'use strict';
    globalThis.Date = undefined;
    globalThis.Intl = undefined;
    globalThis.Promise = undefined;
    globalThis.Atomics = undefined;
    Math.random = () => { throw new Error('Drawing modules must be deterministic'); };
    const factories = new Map([${factories}]);
    const dependencies = new Map(JSON.parse(${literal(dependencies)}));
    const loaded = new Map();
    function load(path) {
      if (loaded.has(path)) return loaded.get(path).exports;
      const factory = factories.get(path);
      if (!factory) throw new Error('Module absent from the frozen graph: ' + path);
      const module = { exports: {} };
      loaded.set(path, module);
      factory(module, module.exports, specifier => {
        const imports = dependencies.get(path);
        const jsonDefault = specifier.startsWith(${JSON.stringify(jsonDefaultPrefix)});
        if (jsonDefault) specifier = specifier.slice(${jsonDefaultPrefix.length});
        if (!Object.hasOwn(imports, specifier)) throw new Error('Undeclared drawing dependency: ' + specifier);
        const value = load(imports[specifier]);
        return jsonDefault ? Object.create(Object(value), { default: { value } }) : value;
      });
      return module.exports;
    }
  `;
  const ids = new Set(owners.map(entity => entity.id));
  const generated: { owner: T; child: unknown }[] = [];
  for (const owner of owners) {
    const {drawingPath:path, assetPath, ...input} = owner;
    if (!path) continue;
    let response: unknown;
    try {
      const json: unknown = runInNewContext(`${loader}
        const readJson = JSON.parse;
        const writeJson = JSON.stringify;
        const isArray = Array.isArray;
        try {
          const draw = load(${JSON.stringify(path)}).default;
          if (typeof draw !== 'function') throw new Error('Expected a default drawing function');
          const result = draw(readJson(${literal(input)}));
          writeJson({ ok: true, output: isArray(result) ? result : null });
        } catch (error) {
          writeJson({ ok: false, message: String(error) });
        }
      `, {}, {
        filename: path, timeout: 500, microtaskMode: 'afterEvaluate',
        contextCodeGeneration: { strings: false, wasm: false },
      });
      if (typeof json !== 'string') throw new Error('Invalid drawing result');
      response = JSON.parse(json);
    } catch {
      // Values thrown by guest code must never be coerced outside the VM timeout.
      throw new DrawingError('DRAWING_EXECUTION', path, `Entity ${owner.id}: module failed or exceeded 500 ms`, [owner.id]);
    }
    const result = response as { ok: boolean; output?: unknown; message?: string };
    if (!result.ok) throw new DrawingError('DRAWING_EXECUTION', path, `Entity ${owner.id}: ${result.message}`, [owner.id]);
    const output = result.output;
    if (!Array.isArray(output)) throw new DrawingError('DRAWING_OUTPUT_INVALID', path, `Entity ${owner.id}: expected an array of entities`, [owner.id]);
    for (const item of output) {
      if (!item || typeof item.id !== 'string' || item.parentId !== owner.id || item.space !== owner.space ||
          !vectorTypes.has(item.type) || item.drawingPath !== undefined || item.assetPath !== undefined) {
        throw new DrawingError('DRAWING_OUTPUT_INVALID', path, `Entity ${owner.id}: expected vector children with their own IDs and matching parent and space`, [owner.id]);
      }
      if (ids.has(item.id)) throw new DrawingError('DUPLICATE_ID', path, `Entity ${owner.id}: drawing ID ${item.id} already exists`, [owner.id, item.id]);
      if ((item.type === 'path' && typeof item.data?.d !== 'string') ||
          (item.type === 'text' && typeof item.data?.text !== 'string') ||
          (item.type === 'connector' && (typeof item.data?.fromId !== 'string' || typeof item.data?.toId !== 'string'))) {
        throw new DrawingError('DRAWING_OUTPUT_INVALID', path, `Entity ${item.id}: missing required ${item.type} data`, [owner.id, item.id]);
      }
      ids.add(item.id);
      generated.push({ owner, child: item });
    }
  }
  return generated;
}

export function analyzeDrawing(path: string, text: string, acceptsSpecifier = isRelativeSpecifier): string[] {
  if (path.endsWith('.json')) return [];
  if (!/\.[cm]?[jt]s$/.test(path)) throw new DrawingError('DEPENDENCY_UNSUPPORTED', path, 'Drawing modules require a JavaScript, TypeScript or JSON dependency');
  const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
  const dependencies: string[] = [];
  const dependency = (specifier: ts.Expression | undefined) => {
    if (!specifier || !ts.isStringLiteralLike(specifier)) throw new DrawingError('DYNAMIC_DEPENDENCY', path, 'Drawing dependencies must be static string literals');
    if (!acceptsSpecifier(specifier.text)) throw new DrawingError('DEPENDENCY_UNSUPPORTED', path, `Only project relative drawing dependencies are supported: ${specifier.text}`);
    dependencies.push(specifier.text);
  };
  function visit(node: ts.Node) {
    if (node.kind === ts.SyntaxKind.AsyncKeyword || ts.isAwaitExpression(node)) {
      throw new DrawingError('DRAWING_EXECUTION', path, 'Drawing modules must run synchronously');
    }
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) { if (node.moduleSpecifier) dependency(node.moduleSpecifier); }
    if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) dependency(node.moduleReference.expression);
    if (ts.isCallExpression(node)) {
      if (node.expression.kind === ts.SyntaxKind.ImportKeyword) throw new DrawingError('DYNAMIC_DEPENDENCY', path, 'Drawing modules require synchronous imports');
      if (ts.isIdentifier(node.expression) && node.expression.text === 'require') dependency(node.arguments[0]);
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  return dependencies;
}
