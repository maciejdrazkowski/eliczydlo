"""Wtyczka pytest: zdejmuje finder editable-install wskazujacy glowne repo.

Wirtualne srodowisko zyje w glownym repo (`src/.venv`) i ma `eliczydlo`
zainstalowane w trybie edytowalnym — jego finder siedzi w `sys.meta_path`,
wiec wygrywa z PYTHONPATH. Bez zdjecia go testy uruchomione w worktree
mierzylyby kod z glownego repo.

Uzycie w worktree (cwd = katalog `src` worktree, interpreter z glownego
`src/.venv`): `python -m pytest -p worktree_src ...` z PYTHONPATH
wskazujacym `src` worktree. Po biegu potwierdzic, ze
`eliczydlo.__file__` wskazuje worktree — bieg bez tego potwierdzenia
nie dowodzi niczego o testowanej galezi.
"""

import sys


def _to_editable(finder: object) -> bool:
    nazwa = getattr(type(finder), "__module__", "") or ""
    return nazwa.startswith("__editable__")


sys.meta_path[:] = [f for f in sys.meta_path if not _to_editable(f)]

for modul in [m for m in sys.modules if m == "eliczydlo" or m.startswith("eliczydlo.")]:
    del sys.modules[modul]
