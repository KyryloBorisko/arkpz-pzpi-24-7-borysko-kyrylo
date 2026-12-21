"""Native перевіряє детермінований Ed25519, без Arduino RNG і генерації ключів."""
Import("env")


def without_arduino_rng(build_env, node):
    path = str(node).replace("\\", "/")
    if path.endswith("/Crypto/RNG.cpp"):
        return None
    return node


env.AddBuildMiddleware(without_arduino_rng)
if env.subst("$PIOENV") == "integration":
    # PlatformIO класифікує -static-lib* як CCFLAGS, тому задаємо також лінкеру.
    env.Append(LINKFLAGS=["-static", "-static-libgcc", "-static-libstdc++"])
