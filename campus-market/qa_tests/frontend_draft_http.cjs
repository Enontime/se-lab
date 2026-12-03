/** Run the real form handler against Flask over loopback; DOM objects are fixtures. */
const fs = require("node:fs");
const vm = require("node:vm");

async function main() {
  const [base, id, mode, field] = process.argv.slice(2);
  const source = fs.readFileSync("app/static/js/site.js", "utf8");
  const anchor = "  void boot();";
  if (source.split(anchor).length !== 2) throw new Error("Unexpected UI boot anchor");
  const calls = [];
  const nodes = new Map();
  const location = {hash: "#/publish"};
  const fields = {
    title: "教材", category: "书籍", price: "0", item_condition: "九成新",
    trade_location: "校内", description: "完整教材",
  };
  fields[field] = "";
  const context = {
    console, location, URLSearchParams, clearTimeout() {}, setTimeout() {},
    sessionStorage: {getItem() { return ""; }},
    document: {
      getElementById(name) {
        if (!nodes.has(name)) nodes.set(name, {});
        return nodes.get(name);
      },
      addEventListener() {},
    },
    window: {addEventListener() {}},
    FormData: class {
      [Symbol.iterator]() { return Object.entries(fields)[Symbol.iterator](); }
    },
    async fetch(url, options) {
      const response = await fetch(new URL(url, base), options);
      calls.push({url, method: options.method, status: response.status,
        body: options.body ? JSON.parse(options.body) : null});
      return response;
    },
  };
  vm.createContext(context);
  vm.runInContext(source.replace(anchor, "  globalThis.testForm = {handleForm, state};"), context);
  const {handleForm, state} = context.testForm;
  state.user = {id: 1, account_type: "NORMAL"};
  state.token = process.env.LAB4_TEST_TOKEN;
  let error = null;
  try {
    await handleForm({dataset: {form: "product", id, status: "DRAFT"}}, {value: mode});
  } catch (exc) {
    error = {code: exc.code, message: exc.message};
  }
  console.log(JSON.stringify({calls, error, toast: nodes.get("toast").textContent || null}));
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
