const path = require("node:path");
const postcss = require("postcss");
const { compile, optimize, Features, Polyfills } = require("@tailwindcss/node");
const { Scanner } = require("@tailwindcss/oxide");

/**
 * PostCSS plugin for Tailwind CSS v4 using already-installed @tailwindcss/node
 * and @tailwindcss/oxide so `next build --webpack` compiles utility classes
 * without adding external packages.
 */
function tailwindWebpackPlugin() {
  return {
    postcssPlugin: "stage-tailwind-v4-webpack",
    async Once(root, { result }) {
      const from = result.opts.from;
      if (!from) return;
      const rawCss = root.toString();
      if (!/@(import|reference|theme|variant|config|plugin|apply|tailwind)\b/.test(rawCss)) {
        return;
      }

      const base = path.dirname(path.resolve(from));
      const compiler = await compile(rawCss, {
        from,
        base,
        onDependency: () => {},
        shouldRewriteUrls: true,
        polyfills: Polyfills.All,
      });

      if (compiler.features === Features.None) return;

      const cwd = process.cwd();
      const sources = (
        compiler.root === "none"
          ? []
          : compiler.root === null
            ? [{ base: cwd, pattern: "**/*", negated: false }]
            : [{ ...compiler.root, negated: false }]
      ).concat(compiler.sources);

      const scanner = new Scanner({ sources });
      const candidates = new Set();
      if (compiler.features & Features.Utilities) {
        for (const c of scanner.scan()) {
          candidates.add(c);
        }
      }

      const built = compiler.build([...candidates]);
      const finalCss =
        process.env.NODE_ENV === "production"
          ? optimize(built, { minify: true }).code
          : built;

      result.root = postcss.parse(finalCss, { from });
    },
  };
}
tailwindWebpackPlugin.postcss = true;

module.exports = tailwindWebpackPlugin;
