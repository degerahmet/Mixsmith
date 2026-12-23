/**
 * A scripted stand-in for Ollama. It answers like the real server does (NDJSON streams, tool
 * calls), but holds no model: "track 12 ... by 3 dB" becomes one gain change and a sentence.
 * It proves that the studio works with an assistant, not that a model is any good.
 */
import { createServer } from "node:http";

const MODEL = "qwen3:4b";
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function reply(messages) {
  const asked = messages.findLastIndex((message) => message.role === "user");
  const answered = messages.slice(asked).some((message) => message.role === "tool");
  const order = /track (\d+).* by (\d+) dB/.exec(messages[asked]?.content ?? "");
  if (!order || answered) {
    const text = answered
      ? "I turned that track down. Please listen to both versions and decide."
      : "Tell me which track to change. I can measure the mix, but I cannot hear it.";
    return text.split(/(?<= )/).map((content) => ({ role: "assistant", content }));
  }
  const args = { track_id: Number(order[1]), gain_db: -Number(order[2]) };
  const call = { function: { name: "set_track_gain", arguments: args } };
  return [{ role: "assistant", content: "", tool_calls: [call] }];
}

const server = createServer(async (request, response) => {
  let body = "";
  for await (const chunk of request) body += chunk;
  const json = (value) => {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(value));
  };
  switch (request.url) {
    case "/api/version":
      return json({ version: "0.12.3" });
    case "/api/tags":
      return json({
        models: [{ name: MODEL, model: MODEL, size: 2.6e9, digest: "test", details: {} }],
      });
    case "/api/show":
      return json({
        capabilities: ["completion", "tools"],
        details: { family: "qwen3", parameter_size: "4B" },
        model_info: { "general.architecture": "qwen3", "qwen3.context_length": 40960 },
      });
    case "/api/ps":
      return json({ models: [] });
    case "/api/chat":
      response.setHeader("Content-Type", "application/x-ndjson");
      for (const message of reply(JSON.parse(body).messages)) {
        response.write(`${JSON.stringify({ model: MODEL, message, done: false })}\n`);
        await pause(30);
      }
      return response.end(
        `${JSON.stringify({ model: MODEL, message: { role: "assistant", content: "" }, done: true, done_reason: "stop", prompt_eval_count: 1000, eval_count: 20 })}\n`,
      );
    default:
      return json({});
  }
});
server.listen(Number(process.argv[2]), "127.0.0.1");
