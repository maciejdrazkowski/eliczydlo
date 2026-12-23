"""Każda operacja i encja zapisywana do dziennika ma polską nazwę w `uslugi/historia.py`.

Test czyta kod przez `ast` i nie importuje programu. Operację i encję zbiera tylko z wywołań
`zapisz`, `zapisz_probe` (z `core.dziennik`) i `zapisz_wpis_z_plikiem` (z `core.plik_wyniku`),
gdy argument jest literałem albo stałą z tego samego modułu. Inne miejsca (parametr, f-string,
zmienna lokalna, stała z innego modułu) stoją w słownikach `NIEJAWNE_*`, wpisanych ręcznie z kodu.
Nowe takie miejsce spoza słownika to czerwony test z plikiem i linią.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "eliczydlo"
HISTORIA = SRC / "uslugi" / "historia.py"
ZAPISY = {"zapisz", "zapisz_probe", "zapisz_wpis_z_plikiem"}
#: Moduły, które tylko przekazują operację dalej; ich wołający są zbierani osobno.
PRZEKAZNIKI = {"core/dziennik.py", "core/plik_wyniku.py"}
#: Napis -> powód, dla dwóch różnych operacji o tym samym napisie. Pusty: takiej pary nie ma.
DOPUSZCZONE_DUPLIKATY: dict[str, str] = {}

#: (plik względem src/eliczydlo, funkcja) -> nazwy operacji, które miejsce może zapisać.
NIEJAWNE_OPERACJE: dict[tuple[str, str], tuple[str, ...]] = {
    ("kpir/model.py", "_zapisz_wpis"): ("ksiegowanie_wynagrodzenia_platnika_kpir", "ksiegowanie_roznicy_kursowej_kpir", "ksiegowanie_listy_plac_kpir"),
    ("ksef/rozstrzygnij.py", "_zamknij"): ("faktura_proba_rozstrzygnieta", "faktura_proba_rozstrzygnieta_recznie"),
    ("ksiegi/polityka.py", "ustal"): ("zastapienie_polityki_rachunkowosci", "ustalenie_polityki_rachunkowosci"),
    ("uslugi/dokumenty.py", "_zapisz_rozstrzygniecie"): ("duplikat_dokumentu_oznaczony", "duplikat_dokumentu_odrzucony"),
    ("uslugi/faktury.py", "_zapisz_odmowe_kpir"): (
        "faktura_dokonczenie_ksiegowania.odmowa_kpir", "faktura_zaksiegowanie.odmowa_kpir", "faktura_korygujaca_zaksiegowanie.odmowa_kpir"),
    ("uslugi/faktury.py", "_zdanie_nie_dokonczono"): (
        "faktura_dokonczenie_ksiegowania.nie_dokonczono", "faktura_zaksiegowanie.nie_dokonczono", "faktura_korygujaca_zaksiegowanie.nie_dokonczono"),
    ("uslugi/jpk.py", "_zapisz_wynik_wysylki"): ("wysylka_jpk_v7m", "wysylka_jpk_v7k", "wysylka_jpk_v7m.dopytanie", "wysylka_jpk_v7k.dopytanie"),
    ("uslugi/jpk.py", "_zamknij_probe_po_bledzie"): ("wysylka_jpk_v7m.odrzucona", "wysylka_jpk_v7k.odrzucona"),
    ("uslugi/edeklaracje.py", "_dziennik"): (
        "edeklaracje_wynik", "edeklaracje_wysylka_rozpoczeta", "edeklaracje_numer_referencyjny", "edeklaracje_odpytywanie_przerwane"),
    ("uslugi/ordynacja.py", "_dziennik"): (
        "pelnomocnictwo_dodane", "interpretacja_dodana", "pismo_dodane", "mdr_schemat_dodany", "mdr_stosowanie_dodane"),
    ("uslugi/ordynacja.py", "uniewaznij_wpis"): (
        "pelnomocnictwo_uniewazniono", "interpretacja_uniewazniono", "pismo_uniewazniono", "mdr_uniewazniono"),
    ("uslugi/place.py", "_zapisz_deklaracje"): ("pit4r_zapisany", "pit8ar_zapisany"),
    ("uslugi/mail.py", "_zapisz_nieudana"): ("faktura_email_wyslana.nieudana", "podsumowanie_email_wyslane.nieudana"),
    ("uslugi/mail.py", "wyslij_wiadomosc"): (
        "faktura_email_wyslana", "faktura_email_wyslana.proba", "podsumowanie_email_wyslane", "podsumowanie_email_wyslane.proba"),
    ("rejestr_vat/przemieszczenia.py", "_anuluj_wiersz"): (
        "rejestr_vat.przemieszczenie.anulowanie", "rejestr_vat.call_off.anulowanie", "rejestr_vat.call_off_zdarzenie.anulowanie"),
    ("uslugi/backup.py", "_odtworz_i_zapisz"): ("backup_testuj_odtworzenie", "backup_testuj_odtworzenie.nieudana"),
    ("uslugi/ustawienia.py", "zapisz_srodowisko_jednorazowe"): ("ksef_srodowisko_jednorazowe", "jpk_srodowisko_jednorazowe"),
    ("uslugi/zdarzenia_podmiotu.py", "zapisz_zdarzenie"): (
        "podmiot.zdarzenie.wpis_krs", "podmiot.zdarzenie.zbycie_udzialow", "podmiot.zdarzenie.zmiana_krs",
        "podmiot.zdarzenie.umowa_spolki", "podmiot.zdarzenie.uchwala_zatwierdzenia", "podmiot.zdarzenie.wykreslenie"),
}

#: Te same miejsca dla encji.
NIEJAWNE_ENCJE: dict[tuple[str, str], tuple[str, ...]] = {
    ("uslugi/jpk.py", "przenies_stare_upo_testowe"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/jpk.py", "zamknij_probe"): ("proba_wysylki_jpk", "proba_wysylki_jpk_v7k"),
    ("uslugi/jpk.py", "_zapisz_wynik_wysylki"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/jpk.py", "_zamknij_probe_po_bledzie"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/vat_kasowy.py", "cofnij_zaplate"): ("faktura_sprzedazy", "faktura_zakupu"),
    ("uslugi/dywidenda.py", "usun_wpis"): ("dywidenda", "odsetki_wspolnika"),
    ("uslugi/ordynacja.py", "_dziennik"): ("pelnomocnictwo", "interpretacja_indywidualna", "pismo_organu", "mdr_informacja"),
    ("uslugi/ordynacja.py", "uniewaznij_wpis"): ("pelnomocnictwo", "interpretacja_indywidualna", "pismo_organu", "mdr_informacja"),
    ("uslugi/place.py", "_zapisz_deklaracje"): ("pit4r", "pit8ar"),
    ("uslugi/mail.py", "_zapisz_nieudana"): ("mail", "faktura_sprzedazy"),
    ("rejestr_vat/przemieszczenia.py", "_anuluj_wiersz"): ("rejestr_vat_przemieszczenie", "rejestr_vat_call_off", "rejestr_vat_call_off_zdarzenie"),
    ("uslugi/przeniesienie.py", "przepisz_sciezki"): (
        "faktura_zakupu", "remanent", "faktura_sprzedazy", "jpk_v7m_deklaracja", "jpk_v7m_wysylka", "dokument", "zlozenie",
        "jpk_v7k_deklaracja", "jpk_v7k_wysylka", "faktura_import", "vat_ue_informacja", "plik_oczekujacy", "wspolnik_zgloszenie"),
}


def _slownik(nazwa: str) -> dict[str, str]:
    """Słownik z `historia.py` odczytany przez `ast`, bez importu modułu."""
    for wezel in ast.parse(HISTORIA.read_text(encoding="utf-8")).body:
        cel = wezel.target if isinstance(wezel, ast.AnnAssign) else None
        if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1:
            cel = wezel.targets[0]
        if isinstance(cel, ast.Name) and cel.id == nazwa and isinstance(wezel.value, ast.Dict):
            return {ast.literal_eval(k): ast.literal_eval(v) for k, v in zip(wezel.value.keys, wezel.value.values)}
    raise AssertionError(f"w historia.py nie ma słownika {nazwa}")


def _stale(drzewo: ast.Module) -> dict[str, str]:
    """Stałe napisowe na poziomie modułu, także z adnotacją `Final`."""
    stale: dict[str, str] = {}
    for wezel in drzewo.body:
        if isinstance(wezel, ast.AnnAssign) and isinstance(wezel.target, ast.Name):
            cel, wartosc = wezel.target.id, wezel.value
        elif isinstance(wezel, ast.Assign) and len(wezel.targets) == 1 and isinstance(wezel.targets[0], ast.Name):
            cel, wartosc = wezel.targets[0].id, wezel.value
        else:
            continue
        if isinstance(wartosc, ast.Constant) and isinstance(wartosc.value, str):
            stale[cel] = wartosc.value
    return stale


def _aliasy(drzewo: ast.Module) -> tuple[set[str], dict[str, str]]:
    """Nazwy modułu `core.dziennik` (moduły) i funkcje zapisu (nazwa lokalna -> oryginalna)."""
    moduly: set[str] = set()
    funkcje: dict[str, str] = {}
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.ImportFrom):
            continue
        for alias in wezel.names:
            lokalna = alias.asname or alias.name
            if wezel.module == "eliczydlo.core" and alias.name == "dziennik":
                moduly.add(lokalna)
            elif wezel.module in ("eliczydlo.core.dziennik", "eliczydlo.core.plik_wyniku") and alias.name in ZAPISY:
                funkcje[lokalna] = alias.name
    return moduly, funkcje


def _wywolania(wezel: ast.AST, funkcja: str) -> Iterator[tuple[ast.Call, str]]:
    """Wywołania z nazwą najbliższej otaczającej `def` (`<modul>` poza funkcjami)."""
    for dziecko in ast.iter_child_nodes(wezel):
        if isinstance(dziecko, ast.Call):
            yield dziecko, funkcja
        nowa = dziecko.name if isinstance(dziecko, (ast.FunctionDef, ast.AsyncFunctionDef)) else funkcja
        yield from _wywolania(dziecko, nowa)


def _to_zapis(wywolanie: ast.Call, moduly: set[str], funkcje: dict[str, str]) -> bool:
    fun = wywolanie.func
    if isinstance(fun, ast.Name):
        return funkcje.get(fun.id) in ZAPISY
    return isinstance(fun, ast.Attribute) and isinstance(fun.value, ast.Name) and fun.value.id in moduly and fun.attr in ZAPISY


def _napis(wywolanie: ast.Call, nazwa: str, pozycja: int, stale: dict[str, str]) -> str | None:
    """Napis argumentu (słowo kluczowe albo pozycja) przy literale lub stałej modułu; inaczej None."""
    wezel = next((s.value for s in wywolanie.keywords if s.arg == nazwa), None)
    if wezel is None and len(wywolanie.args) > pozycja:
        wezel = wywolanie.args[pozycja]
    if isinstance(wezel, ast.Constant) and isinstance(wezel.value, str):
        return wezel.value
    if isinstance(wezel, ast.Name):
        return stale.get(wezel.id)
    return None


def _skan() -> tuple[set[str], set[str], dict[tuple[str, str], list[int]], dict[tuple[str, str], list[int]]]:
    operacje: set[str] = set()
    encje: set[str] = set()
    niejawne_op: dict[tuple[str, str], list[int]] = {}
    niejawne_enc: dict[tuple[str, str], list[int]] = {}
    for plik in sorted(SRC.rglob("*.py")):
        rel = plik.relative_to(SRC).as_posix()
        if rel in PRZEKAZNIKI:
            continue
        drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=rel)
        moduly, funkcje = _aliasy(drzewo)
        stale = _stale(drzewo)
        for wywolanie, funkcja in _wywolania(drzewo, "<modul>"):
            if not _to_zapis(wywolanie, moduly, funkcje):
                continue
            for nazwa, pozycja, zbior, niejawne in (("operacja", 1, operacje, niejawne_op), ("encja", 2, encje, niejawne_enc)):
                napis = _napis(wywolanie, nazwa, pozycja, stale)
                if napis is None:
                    niejawne.setdefault((rel, funkcja), []).append(wywolanie.lineno)
                else:
                    zbior.add(napis)
    return operacje, encje, niejawne_op, niejawne_enc


def test_kazda_zapisana_operacja_i_encja_ma_polska_nazwe():
    operacje, encje, niejawne_op, niejawne_enc = _skan()
    nazwy_op, nazwy_enc = _slownik("OPISY_OPERACJI"), _slownik("ETYKIETY_ENCJI")
    problemy = [f"operacja bez nazwy: {o}" for o in sorted(operacje) if o.removesuffix(".nieudana") not in nazwy_op]
    problemy += [f"encja bez nazwy: {e}" for e in sorted(encje) if e not in nazwy_enc]
    for (plik, funkcja), linie in sorted(niejawne_op.items()):
        if (plik, funkcja) not in NIEJAWNE_OPERACJE:
            problemy.append(f"{plik}:{linie[0]} w {funkcja}: operacja nie jest literałem ani stałą, a miejsca nie ma w NIEJAWNE_OPERACJE")
    for (plik, funkcja), linie in sorted(niejawne_enc.items()):
        if (plik, funkcja) not in NIEJAWNE_ENCJE:
            problemy.append(f"{plik}:{linie[0]} w {funkcja}: encja nie jest literałem ani stałą, a miejsca nie ma w NIEJAWNE_ENCJE")
    for klucz, nazwy in NIEJAWNE_OPERACJE.items():
        problemy += [f"{klucz}: operacja bez nazwy: {n}" for n in nazwy if n.removesuffix(".nieudana") not in nazwy_op]
    for klucz, nazwy in NIEJAWNE_ENCJE.items():
        problemy += [f"{klucz}: encja bez nazwy: {n}" for n in nazwy if n not in nazwy_enc]
    assert not problemy, "\n".join(problemy)


def test_zbieracz_naprawde_zbiera_znane_nazwy():
    operacje, encje, _, _ = _skan()
    assert "faktura_zaksiegowanie" in operacje
    assert "faktura_sprzedazy" in encje
    assert len(operacje) >= 200
    assert len(encje) >= 50


def test_rozne_operacje_nie_maja_tego_samego_napisu():
    grupy: dict[str, list[str]] = {}
    for klucz, napis in _slownik("OPISY_OPERACJI").items():
        grupy.setdefault(napis, []).append(klucz)
    powtorki = {n: k for n, k in grupy.items() if len(k) > 1 and n not in DOPUSZCZONE_DUPLIKATY}
    assert not powtorki, f"ten sam napis dla różnych operacji: {powtorki}"
