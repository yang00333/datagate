// Runs docs/gate.js on a list of tool calls read from stdin; prints results as JSON.
import { readFileSync } from "node:fs";
import { Gate } from "../docs/gate.js";

const demo = JSON.parse(readFileSync(new URL("../docs/demo-data.json", import.meta.url)));
const calls = JSON.parse(readFileSync(0, "utf8"));
const out = calls.map(([key, tool, args]) => new Gate(demo, key).call(tool, args));
process.stdout.write(JSON.stringify(out));
