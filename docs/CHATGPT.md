# Using it with ChatGPT

*Checked against OpenAI's documentation in December 2026. This route has not been tested with this project.*

Claude Desktop starts local servers directly. ChatGPT does not: it connects to custom MCP servers from the web, so it needs a bridge. OpenAI's [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels.md) does this for local stdio servers without opening your network, by making only outgoing connections.

**Things to weigh first**

- It needs an OpenAI Platform account and a runtime API key for the tunnel program. It does not call a model through the API, but it is an extra credential to look after.
- OpenAI's pages do not clearly say which ChatGPT plans can add custom servers. Check that **Add custom MCP server** appears in your account before doing the rest.
- The tunnel program must be running on your PC whenever you use it.
- Your listening data passes through OpenAI's tunnel service.

For one person at one PC, Claude Desktop is the simpler choice. Both can share the same preferences and history, because those live on your computer.

**Steps**

1. In ChatGPT on the web, open **Plugins**, choose **+**, and confirm **Add custom MCP server** is offered.
2. In [Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels), create a tunnel associated with your ChatGPT workspace, and download `tunnel-client`.
3. In PowerShell, with your own values:

   ```powershell
   $env:CONTROL_PLANE_API_KEY = Read-Host "Runtime API key"
   .\tunnel-client.exe init --sample sample_mcp_stdio_local --profile music-curator `
     --tunnel-id tunnel_YOUR_ID `
     --mcp-command "C:\Users\YOU\Music-Gen\.venv\Scripts\python.exe -m music_curator"
   .\tunnel-client.exe doctor --profile music-curator --explain
   .\tunnel-client.exe run --profile music-curator
   ```

4. Back in **Add custom MCP server**, choose **Tunnel**, select yours, and create it.
5. In a new chat, enable it and say: *"Call get_curator_guide and follow it."*

ChatGPT asks for confirmation before any tool that changes something.

**Do not** put this server behind a general-purpose tunnel such as ngrok. It has no login of its own, so anyone who found the address could control your account.
