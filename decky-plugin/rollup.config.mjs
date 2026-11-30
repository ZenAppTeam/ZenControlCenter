import commonjs from '@rollup/plugin-commonjs';
import json from '@rollup/plugin-json';
import { nodeResolve } from '@rollup/plugin-node-resolve';
import replace from '@rollup/plugin-replace';
import typescript from '@rollup/plugin-typescript';
import importAssets from 'rollup-plugin-import-assets';

// CONFIRMED on real hardware, two rounds:
// Round 1 failure: "Unexpected token 'export'" — this installed Decky
// Loader fetches plugin JS as text and runs it through eval(), which can
// never parse a top-level `export` statement. Fixed by IIFE output
// instead of the modern @decky/rollup preset's ESM output.
// Round 2 failure: "Legacy methods may not be used on api_version..." —
// caused by plugin.json declaring api_version (any value), which tells
// this Decky Loader to expect the MODERN @decky/api protocol; it then
// correctly refuses this plugin's legacy decky-frontend-lib
// callPluginMethod calls. Fixed by removing api_version from plugin.json
// entirely (confirmed against a real, independent report of the same
// error with the same cause and fix: SteamDeckHomebrew/decky-plugin-
// database PR #1102). This file and package.json must stay fully on the
// legacy decky-frontend-lib stack — no @decky/ui, @decky/api, or
// @decky/rollup anywhere — mixing the two stacks is what caused the
// inconsistency that led to this confusion in the first place.
export default {
  input: './src/index.tsx',
  plugins: [
    commonjs(),
    nodeResolve(),
    typescript(),
    json(),
    replace({
      preventAssignment: false,
      'process.env.NODE_ENV': JSON.stringify('production'),
    }),
    importAssets({
      publicPath: `http://127.0.0.1:1337/plugins/zen-quick-access/`,
    }),
  ],
  context: 'window',
  external: ['react', 'react-dom', 'decky-frontend-lib'],
  output: {
    file: 'dist/index.js',
    globals: {
      react: 'SP_REACT',
      'react-dom': 'SP_REACTDOM',
      'decky-frontend-lib': 'DFL',
    },
    format: 'iife',
    exports: 'default',
  },
};
