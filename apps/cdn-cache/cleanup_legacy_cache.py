"""Remove only legacy Nginx levels=1:2 objects before the shard starts."""
import errno
import os
import re
import sys


DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def cache_dirs(parent, pattern):
    """Open matching directories relative to the mount, without following links."""
    with os.scandir(parent) as entries:
        for entry in entries:
            if not re.fullmatch(pattern, entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            child = os.open(entry.name, DIRECTORY, dir_fd=parent)
            try:
                yield entry.name, child
            finally:
                os.close(child)


def remove_empty(parent, name):
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError as error:
        if error.errno != errno.ENOTEMPTY:
            raise


def cleanup(root):
    removed = 0
    for first, outer in cache_dirs(root, "[0-9a-f]"):
        for second, inner in cache_dirs(outer, "[0-9a-f]{2}"):
            # A digest ending in abc lives in c/ab/<digest>.
            digest = re.compile("[0-9a-f]{29}" + second + first)
            with os.scandir(inner) as files:
                for entry in files:
                    if digest.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                        os.unlink(entry.name, dir_fd=inner)
                        removed += 1
            remove_empty(outer, second)
        remove_empty(root, first)
    return removed


if __name__ == "__main__":
    root = os.open(sys.argv[1], DIRECTORY)
    try:
        print(f"Removed {cleanup(root)} legacy cache files")
    finally:
        os.close(root)
