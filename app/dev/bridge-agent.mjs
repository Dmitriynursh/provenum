// Мост разработки с агентом на записанных ответах (app/dev/agent-script.json). Только для разработки.
process.env.PROVENUM_DEV_AGENT ??= "app/dev/agent-script.json";
await import("./bridge.mjs");
