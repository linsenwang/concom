const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");

const python = process.env.CC_PYTHON || [
  path.join(__dirname, ".venv/bin/python"),
  path.join(os.homedir(), "miniconda3/bin/python"),
].find(p => fs.existsSync(p)) || "python3";

module.exports = {
  apps: [
    {
      name: "xbox",
      script: "./main.py",
      interpreter: python,
      cwd: __dirname,
      exec_mode: "fork",
      instances: 1,
      // Standby keeps SDL warm. Explicit idle exit (75) must stay stopped.
      autorestart: true,
      stop_exit_codes: [0, 75],
      max_restarts: 10,
      min_uptime: "10s",
      kill_timeout: 5000,
      watch: false,
      merge_logs: true,
      env: {
        PYTHONUNBUFFERED: "1",
        PATH: [process.env.PATH, "/opt/homebrew/bin", "/usr/local/bin"].join(":"),
      },
    },
  ],
};
