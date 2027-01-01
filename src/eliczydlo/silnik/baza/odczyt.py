"""Odczyt wierszy do sum i do wydruku dla urzędu.

Funkcje zwracają podzapytanie w nawiasie, do wklejenia po `FROM`. Sumy biorą wiersze z
`sql_czynne`, a dokument dla urzędu buduje się z `sql_do_wydruku`.
"""

from __future__ import annotations

from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli


def sql_czynne(tabela: str) -> str:
    opis = _opis(tabela)
    return _podzapytanie(tabela, _warunki_czynne(tabela, opis, "a"))


def sql_do_wydruku(tabela: str) -> str:
    opis = _opis(tabela)
    warunki = _warunki_czynne(tabela, opis, "a")
    if opis.klasa is Klasa.ZAPIS:
        # Para storno i wpis zniesiony w tym samym miesiącu nie trafia do wydruku. Miesiąc
        # bierze się z kolumny okresu, bez niej nie wiadomo, która para jest w jednym miesiącu.
        if opis.data_okresu is None:
            raise ValueError(f"Tabela {tabela}: wydruk zapisów wymaga data_okresu.")
        warunki.append(_para_w_tym_samym_miesiacu(tabela, opis, opis.data_okresu))
    return _podzapytanie(tabela, warunki)


def _opis(tabela: str) -> OpisTabeli:
    opis = TABELE.get(tabela)
    if opis is None:
        raise ValueError(f"Tabela {tabela} nie ma opisu.")
    return opis


def _podzapytanie(tabela: str, warunki: list[str]) -> str:
    where = " AND ".join(warunki) or "1 = 1"
    return f"(SELECT * FROM {tabela} AS a WHERE {where})"


def _warunki_czynne(tabela: str, opis: OpisTabeli, alias: str) -> list[str]:
    if opis.klasa is Klasa.ZAPIS:
        # Zapis bez pozycji nie ma zatwierdzenia, a jego storno liczy się w sumie od razu.
        return [f"{alias}.zatwierdzono IS NOT NULL"] if opis.pozycje else []
    if opis.klasa is Klasa.DOKUMENT:
        warunki = [f"{alias}.zatwierdzono IS NOT NULL"]
        if opis.korekta == "calosc":
            # Korekta całości zastępuje dokument, więc stary wypada z sum.
            warunki.append(
                f"NOT EXISTS (SELECT 1 FROM {tabela} AS c "
                f"WHERE c.koryguje_id = {alias}.id AND c.zatwierdzono IS NOT NULL)"
            )
        return warunki
    raise ValueError(f"Tabela {tabela}: odczyt czynnych wierszy nie obsługuje klasy {opis.klasa}.")


def _para_w_tym_samym_miesiacu(tabela: str, opis: OpisTabeli, kolumna: str) -> str:
    czynny_s = " AND ".join(_warunki_czynne(tabela, opis, "s") or ["1 = 1"])
    return (
        f"NOT EXISTS (SELECT 1 FROM {tabela} AS s JOIN {tabela} AS o ON o.id = s.koryguje_id "
        f"WHERE s.rodzaj_zapisu = 'storno' AND {czynny_s} "
        f"AND substr(s.{kolumna}, 1, 7) = substr(o.{kolumna}, 1, 7) "
        "AND a.id IN (s.id, o.id))"
    )
