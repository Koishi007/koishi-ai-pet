'use strict';

/** 桥的运行日志：一行一条写 stderr，由 Python 侧收集进主日志；stdout 只留就绪行。 */
function stamp() {
  return new Date().toTimeString().slice(0, 8);
}

function log(scope, message) {
  process.stderr.write(`[${stamp()}] [${scope}] ${message}\n`);
}

module.exports = { log };
