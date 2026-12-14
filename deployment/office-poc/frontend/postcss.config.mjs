import { fileURLToPath } from "node:url";

const pluginPath = fileURLToPath(
  new URL("./tailwind-postcss-plugin.cjs", import.meta.url)
);

export default {
  plugins: {
    [pluginPath]: {},
  },
};
