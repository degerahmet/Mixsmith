/* The program inside Mixsmith.app. It runs the bundled Python in this process, so that macOS
 * shows Mixsmith, with its own name and icon, and not Python. */

#include <dlfcn.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void) {
    char raw[PATH_MAX], program[PATH_MAX], python[PATH_MAX], library[PATH_MAX];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) != 0 || realpath(raw, program) == NULL) return 1;
    const char *folder = dirname(program); /* Mixsmith.app/Contents/MacOS */
    if (snprintf(python, sizeof python, "%s/../Resources/python/bin/python3", folder) >=
            (int)sizeof python ||
        snprintf(library, sizeof library, "%s/../Resources/python/lib/" LIBPYTHON, folder) >=
            (int)sizeof library)
        return 1;
    char executable[PATH_MAX];
    if (realpath(python, executable) == NULL) return 1;

    void *handle = dlopen(library, RTLD_NOW | RTLD_GLOBAL);
    int (*run)(int, char **) = handle ? (int (*)(int, char **))dlsym(handle, "Py_BytesMain") : NULL;
    if (run == NULL) {
        fprintf(stderr, "Mixsmith: %s\n", dlerror());
        return 1;
    }
    /* -I: nothing from the user's own Python installation or environment. */
    char *arguments[] = {executable, "-I", "-m", "app.desktop", NULL};
    return run(4, arguments);
}
