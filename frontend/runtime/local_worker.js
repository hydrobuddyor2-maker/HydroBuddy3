import { localEngineRequest } from "./local_engine.js";

globalThis.onmessage = async ({ data }) => {
  const { id, method, path, body } = data;
  try {
    const response = await localEngineRequest(method, path, body);
    globalThis.postMessage({ id, response });
  } catch (error) {
    globalThis.postMessage({ id, error: String(error) });
  }
};
