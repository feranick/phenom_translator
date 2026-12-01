@echo off
rem phnt - the phenom-translator command line (installed by phnt-setup)
"%~dp0..\python\python.exe" -m phenom_translator.cli %*
