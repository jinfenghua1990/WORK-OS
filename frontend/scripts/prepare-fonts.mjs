import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { existsSync } from "node:fs";
const script = fileURLToPath(new URL("./prepare_fonts.py", import.meta.url));
const venv = fileURLToPath(new URL("../../backend/.venv/Scripts/python.exe", import.meta.url));
const candidates = [...(existsSync(venv) ? [[venv]] : []), ["python3"], ["python"], ["py", "-3"]];
for (const [exe, ...args] of candidates) {
  const probe = spawnSync(exe, [...args, "-c", "import sys; sys.exit(0 if sys.version_info.major == 3 else 1)"], { stdio: "ignore" });
  if (probe.error || probe.status !== 0) continue;
  const result = spawnSync(exe, [...args, script], { stdio: "inherit" });
  process.exit(result.status ?? 1);
}
console.error("Python 3 is required to prepare the official WORK-OS fonts.");
process.exit(1);
