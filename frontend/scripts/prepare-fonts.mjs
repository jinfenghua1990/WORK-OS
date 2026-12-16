import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
const script = fileURLToPath(new URL("./prepare_fonts.py", import.meta.url));
for (const [exe, ...args] of [["python3"], ["python"], ["py", "-3"]]) {
  const result = spawnSync(exe, [...args, script], { stdio: "inherit" });
  if (result.error?.code === "ENOENT") continue;
  process.exit(result.status ?? 1);
}
console.error("Python 3 is required to prepare the official WORK-OS fonts.");
process.exit(1);
