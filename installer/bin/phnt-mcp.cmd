@echo off
rem phnt-mcp - the MCP server (stdio; installed by phnt-setup)
"%~dp0..\python\python.exe" -m phenom_translator.mcp_server %*
