// Load the generated CommonJS entry point in a fresh Node process. Substitute
// just the two host modules: the bundle and its built-in dependencies are real.
const assert = require('node:assert/strict');
const Module = require('node:module');

class Plugin {}
const host = {Plugin, ItemView: class {}};
const load = Module._load;
Module._load = function (name, ...args) {
  if (name === 'obsidian') return host;
  if (name === '@codemirror/view') return {};
  return load.call(this, name, ...args);
};

try {
  const Entry = require(process.argv[2]);
  assert.ok(Entry.prototype instanceof Plugin, 'expected an Obsidian plugin class');
  assert.equal(typeof Entry.prototype.onload, 'function');
} finally {
  Module._load = load;
}
