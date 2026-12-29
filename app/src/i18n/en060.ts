import type { ru060 } from "./ru060";
import type { Entry } from "./index";

export const en060: Record<keyof typeof ru060, Entry> = {
  "chat.draft": "Draft: numbers are still being checked", "chat.blank": "number is being checked",
  "chat.done": "Done in {s}", "chat.doneOther": "Work log, {s}", "chat.queued": "Waiting: another answer has to finish first",
  "chat.steps": { one: "{n} action", other: "{n} actions" },
  "chat.copy": "Copy answer", "chat.edit": "Edit question", "chat.edit.send": "Ask again", "chat.edit.label": "Edited question",
  "chat.replaced": "Earlier version of the question", "chat.replaced.steps": "Steps added by the earlier answer are still in the analysis.", "chat.replaced.board": "Dashboard changes from the earlier answer are still there. You can revert them with “Undo changes” below it.",
  "chat.by": "Answered by {model}", "chat.external": "What will be sent",

  "mp.label": "Model: {name}", "mp.title": "Which model answers the next questions", "mp.setup": "Set up models", "mp.need": "missing: {what}", "mp.running": "The model changes from the next question", "mp.set": "{name} will answer",

  "sl.title": "Commands", "sl.hint": "/ commands, @ tables", "sl.none": "No such command",
  "sl.about": "overview", "sl.about.text": "What is in this data and what period does it cover?", "sl.compare": "compare", "sl.compare.text": "Compare the last month with the previous one and show what changed the most.",
  "sl.why": "why", "sl.why.text": "Why did the metric change? Break the change down into parts.", "sl.check": "check", "sl.check.text": "Check the data for duplicates, gaps and odd values.",
  "sl.build": "build", "sl.build.text": "Build a dashboard: key metrics, monthly trend and a breakdown by group.",
  "sl.tables": "tables", "sl.tables.hint": "Open the table picker", "sl.file": "file", "sl.file.hint": "Add an Excel, CSV or Parquet file", "sl.model": "model", "sl.model.hint": "Choose which model answers",

  "fi.btn": "Add file", "fi.btn.title": "An Excel, CSV or Parquet file: it becomes a source and is selected for the question", "fi.title": "New file for the question", "fi.over": "Drop the file and you can ask about it",
  "fi.bad": "The program reads Excel (xlsx), CSV, TSV, TXT and Parquet files.", "fi.done": "The file is added and selected for the question", "fi.swapped": "The file is added. The earlier table selection was cleared: one question uses one source.", "fi.untrusted": "Trust the project first: files are not added to someone else’s project.",

  "tab.list": "Open tabs", "tab.close": "Close tab “{name}”", "tab.run": "answer in progress", "tab.wait": "waiting for you", "tab.ready": "answer ready",

  "md.lead": "A model answers questions asked in plain words. You can have several connections and switch models right next to the question box. Keys are stored in Windows and never shown again.",
  "md.add": "Add a connection", "md.first": "To begin, choose whose model to use",
  "md.kind.anthropic": "Anthropic", "md.kind.anthropic.text": "Claude models. Needs a key", "md.kind.openai": "OpenAI", "md.kind.openai.text": "GPT models. Needs a key", "md.kind.deepseek": "DeepSeek", "md.kind.deepseek.text": "Needs a key",
  "md.kind.local": "On my computer", "md.kind.local.text": "Ollama, LM Studio and similar. Free, and data stays on this computer", "md.kind.custom": "Another address", "md.kind.custom.text": "A server you connect to the same way as OpenAI",
  "md.active": "answering now", "md.use": "Use", "md.edit": "Edit", "md.remove": "Delete", "md.remove.title": "Delete connection “{name}”?", "md.remove.text": "The key of this connection will be deleted from the Windows credential store. Analyses and answers stay.",
  "md.name": "Name", "md.name.hint": "Optional: helps tell connections apart", "md.new": "New connection: {kind}", "md.change": "Connection: {kind}",
  "md.url": "Address", "md.url.local": "Address on this computer", "md.find": "Find on this computer", "md.finding": "Searching…", "md.find.none": "No running model programs were found. Start Ollama or LM Studio and try again.", "md.find.use": "{name}: {n}",
  "md.models.count": { one: "{n} model", other: "{n} models" },
  "md.http": "An http:// address is not protected: the key and questions travel over the network in the open. Prefer https://.",
  "md.models": "Models", "md.models.hint": "Tick the ones you will use", "md.load": "Show provider’s models", "md.loading": "Requesting…", "md.load.free": "This is free: only the key is sent.", "md.search": "Find a model", "md.manual": "Or type a model name", "md.manual.add": "Add", "md.listEmpty": "The provider listed no suitable models. Type a name yourself.",
  "md.price.known": "Price per million tokens: input ${i}, cached ${c}, output ${o}", "md.price.free": "Free: the model runs on your computer", "md.price.need": "The program does not know this model’s prices. Enter them from the provider’s account: without them spending cannot be counted.", "md.price.own": "It is my own server, nothing to pay", "md.price.edit": "Custom price",
  "md.saved": "Connection saved", "md.removed": "Connection deleted", "md.test": "Check", "md.tested": "checked", "md.untested": "not checked", "md.lim.save": "Save limits", "md.lim.saved": "Limits saved",
  "md.save.need": "To save, add: {what}", "md.need.key": "a key", "md.need.url": "an address", "md.need.model": "at least one model", "md.need.price": "model prices",

  "ext.title": "External tools", "ext.lead": "You can connect external programs and services to the agent over the MCP protocol: a reference book, a wiki, a task tracker. Nothing is connected at first. The agent makes every call only with your consent, and you see what will be sent. Numbers from there do not get into answers: only results of queries to your data count as verified.",
  "ext.add": "Connect", "ext.kind.command": "Program on this computer", "ext.kind.http": "Service at an address", "ext.command": "Command", "ext.command.hint": "For example npx or uvx. The program runs with your rights: connect only what you trust.", "ext.args": "Arguments, one per line", "ext.env": "Variables: NAME=value, one per line", "ext.env.kept": "Saved: {names}. A line NAME= keeps the earlier value.", "ext.url": "Address", "ext.key": "Key, if needed", "ext.keyKept": "The key is saved. Enter a new one to replace it",
  "ext.on": "On", "ext.check": "Check and show tools", "ext.checking": "Connecting…", "ext.check.title": "Start the program?", "ext.check.text": "This command will run with your rights:", "ext.check.do": "Start", "ext.tools": "Tools: turn on the ones you need", "ext.tools.none": "No tools yet. Press “Check and show tools”.", "ext.changed": "description changed, turn it on again", "ext.count": "{n} of {m} on", "ext.level": "External tools do not work when only the schema is sent.",
  "ext.remove.title": "Delete “{name}”?", "ext.remove.text": "Keys and variables of this connection will be deleted from the Windows credential store.", "ext.saved": "Connection saved",
  "err.mcp_error": "The external tool did not connect",

  "set.find": "Find a setting", "set.none": "Nothing found", "set.notify": "Notifications", "set.notify.on": "Tell me when an answer is ready or needs my decision", "set.notify.hint": "Only when the program window is not in view. The notification contains no question text and no numbers.",
  "set.keys": "Keyboard shortcuts", "set.hints": "First-run hints", "set.hints.show": "Show again", "set.hints.shown": "Hints are back on the home screen",
  "key.find": "Search the project and commands", "key.new": "New question", "key.left": "Hide or show the left panel", "key.right": "Hide or show the right panel", "key.talk": "Hide or show the conversation", "key.tabNext": "Next tab", "key.tabPrev": "Previous tab", "key.tabClose": "Close tab",
  "key.undo": "Undo", "key.redo": "Redo", "key.zoom": "Larger, smaller, normal zoom", "key.send": "Send the question", "key.line": "New line in the question", "key.slash": "Commands in the question box", "key.at": "Choose a table in the question box", "key.esc": "Close a list, a window or a number’s passport", "key.keys": "This list",

  "chat.talkOnly": "An explanation without a calculation: the data was not queried.",
  "nt.ready": "The answer is ready", "nt.wait": "The agent is waiting for your decision", "nt.fail": "The answer failed", "nt.body": "Open Provenum to take a look.",

  "hi.title": "Where to start", "hi.close": "Do not show again", "hi.data": "Connect your data", "hi.data.text": "A PostgreSQL database or an Excel or CSV file. The program only reads.", "hi.model": "Connect a model", "hi.model.text": "With your own key, or a free one on your computer.", "hi.ask": "Ask a question", "hi.ask.text": "In plain words. Use / for commands and @ for tables.", "hi.do": "Go",
};
