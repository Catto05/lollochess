// Host MCP Apps minimo per i test: fa la parte di Claude Desktop attorno all'iframe.
import { AppBridge, PostMessageTransport } from "@modelcontextprotocol/ext-apps/app-bridge";

declare global {
  interface Window {
    serverTool(name: string, args: unknown): Promise<any>;
    log: { contexts: any[]; messages: any[] };
    mount(html: string, toolResult: any, options?: { context?: boolean; theme?: "light" | "dark" }): Promise<void>;
  }
}

window.log = { contexts: [], messages: [] };
window.mount = async (html, toolResult, options = {}) => {
  document.querySelector("iframe")?.remove();
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-scripts");
  frame.style.cssText = "width:100%;height:900px;border:0";
  document.body.append(frame);
  const context = options.context !== false;
  const bridge = new AppBridge(
    null,
    { name: "test-host", version: "1" },
    { serverTools: {}, message: { text: {} }, ...(context ? { updateModelContext: { text: {} } } : {}) },
    { hostContext: { theme: options.theme ?? "light" } },
  );
  bridge.oncalltool = (params) => window.serverTool(params.name, params.arguments);
  bridge.onupdatemodelcontext = async (params) => (window.log.contexts.push(params), {});
  bridge.onmessage = async (params) => (window.log.messages.push(params), {});
  bridge.oninitialized = () => void bridge.sendToolResult(toolResult);
  await bridge.connect(new PostMessageTransport(frame.contentWindow!, frame.contentWindow!));
  // CSP predefinita della specifica MCP Apps per una risorsa che non dichiara domini.
  const csp =
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; " +
    "img-src 'self' data:; media-src 'self' data:; connect-src 'none'";
  frame.srcdoc = html.replace("<head>", `<head><meta http-equiv="Content-Security-Policy" content="${csp}">`);
};
