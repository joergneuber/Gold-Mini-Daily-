const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("apps_script/MANUAL_INPUT_SUBMIT.gs", "utf8");
const context = {
  Utilities: {
    DigestAlgorithm: { SHA_256: "SHA_256" },
    Charset: { UTF_8: "UTF_8" },
    computeDigest(_algorithm, value, _charset) {
      return Array.from(crypto.createHash("sha256").update(value, "utf8").digest(), byte =>
        byte > 127 ? byte - 256 : byte
      );
    },
  },
};
vm.createContext(context);
vm.runInContext(source, context, { filename: "MANUAL_INPUT_SUBMIT.gs" });

const headers = [
  "strategy_id", "quantity", "notes", "manual_input_id",
  "snapshot_hash", "submitted_at_utc", "status",
];
const headerMap = Object.fromEntries(headers.map((name, index) => [name, index + 1]));
const values = ["V1E", "1.25", "Grüße", "", "", "", ""];
const formulas = headers.map(() => "");
const snapshot = context.buildInputSnapshot_(headers, headerMap, values, formulas);
const serialized = JSON.stringify(snapshot);
const digest = context.sha256Hex_(serialized);

assert.equal(serialized, '{"notes":"Grüße","quantity":"1.25","strategy_id":"V1E"}');
assert.equal(digest, "9b8f090fc76b9e81f7ba88aaf9ed65a226dc39887ce1893d923e5834fa8ef7b0");
console.log("MANUAL_INPUT Apps Script/Python canonical snapshot hash parity: OK");
