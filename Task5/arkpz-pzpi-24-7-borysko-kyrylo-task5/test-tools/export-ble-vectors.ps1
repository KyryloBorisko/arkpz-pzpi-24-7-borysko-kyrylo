param([string]$Compiler = (Join-Path $env:USERPROFILE '.platformio/packages/toolchain-gccmingw32/bin/g++.exe'))
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$task4 = (Resolve-Path (Join-Path $project '../../Task4/arkpz-pzpi-24-7-borysko-kyrylo-task4')).Path
$fs = New-Object -ComObject Scripting.FileSystemObject
$Compiler = $fs.GetFile((Resolve-Path -LiteralPath $Compiler).Path).ShortPath
$env:Path = (Split-Path $Compiler -Parent) + ';' + $env:Path
$native = $fs.GetFolder((Join-Path $task4 '.pio/build/native')).ShortPath
$deps = $fs.GetFolder((Join-Path $task4 '.pio/libdeps/native')).ShortPath
$source = $fs.GetFolder($PSScriptRoot).ShortPath
$firmware = $fs.GetFolder($task4).ShortPath
$work = Join-Path $project 'app/build/ble-vectors'
New-Item -ItemType Directory -Path $work -Force | Out-Null
$exe = Join-Path ($fs.GetFolder($work).ShortPath) 'fixture.exe'
$libraries = Get-ChildItem -LiteralPath $native -File -Recurse -Filter '*.a'
$objects = Get-ChildItem -LiteralPath (Join-Path $native 'src') -File -Filter '*.o'
& $Compiler -std=gnu++11 -static-libgcc -static-libstdc++ "-I$firmware/include" "-I$firmware/test/test_ble" "-I$deps/Unity/src" "-I$deps/ArduinoJson/src" "$source/ble_vectors.cpp" $objects.FullName "$native/unity_config_build/unity_config.o" $libraries.FullName -o $exe
if ($LASTEXITCODE) { throw 'BLE fixture compilation failed.' }
$fixture = & $exe
if ($LASTEXITCODE) { throw 'BLE fixture execution failed.' }
$assets = Join-Path $project 'app/src/test/resources'
New-Item -ItemType Directory -Path $assets -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $assets 'task4-ble-frames.json'), ($fixture -join "`n") + "`n", [Text.UTF8Encoding]::new($false))

