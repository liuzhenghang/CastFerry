$ErrorActionPreference = "Stop"
python (Join-Path $PSScriptRoot "build_tv.py")
if ($LASTEXITCODE -ne 0) { throw "CastFerry TV build failed." }
