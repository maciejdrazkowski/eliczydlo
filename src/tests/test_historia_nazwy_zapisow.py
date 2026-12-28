"""Każda operacja i encja, którą program zapisuje do dziennika, ma polską nazwę w `uslugi/historia.py`.

Test czyta kod przez `ast` i nie importuje programu. Nazwy zbiera z wywołań `zapisz`, `zapisz_probe`
(`core.dziennik`) i `zapisz_wpis_z_plikiem` (`core.plik_wyniku`), gdy argument da się ustalić statycznie:
literał, stała tego samego modułu, `a if w else b`, f-string z takich części albo zmienna przypisana
w tej samej funkcji. Opakowania (`OPAKOWANIA`) przekazują nazwę dalej: zbierane są argumenty z ich
wywołań, a ciało opakowania nie jest oceniane. Miejsca, których nazwy nie da się ustalić (parametr, pętla,
atrybut), są w słownikach `NIEJAWNE_*`, wpisanych ręcznie. Miejsce spoza słownika i wpis bez miejsca w kodzie
to czerwony test z plikiem i linią.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "eliczydlo"
HISTORIA = SRC / "uslugi" / "historia.py"
ZDARZENIA_PODMIOTU = SRC / "uslugi" / "zdarzenia_podmiotu.py"
ZAPISY = {"zapisz", "zapisz_probe", "zapisz_wpis_z_plikiem"}
MODUL_ZAPISU = {"eliczydlo.core.dziennik", "eliczydlo.core.plik_wyniku"}
#: Moduły, które tylko przekazują nazwę dalej. Ich wołający są zbierani osobno.
PRZEKAZNIKI = {"core/dziennik.py", "core/plik_wyniku.py"}
#: Napis -> powód, dla dwóch różnych operacji o tym samym napisie. Pusty: takiej pary nie ma.
DOPUSZCZONE_DUPLIKATY: dict[str, str] = {}

#: (plik, funkcja) -> (parametr z operacją, szablon nazwy zapisu, parametr z encją albo None).
#: Szablon składa nazwę z wartości parametru, np. `{}.odmowa_kpir`. Wołający funkcji prywatnej są
#: szukani w tym samym pliku, publicznej w całym kodzie.
OPAKOWANIA: dict[tuple[str, str], tuple[str, str, str | None]] = {
    ("uslugi/faktury.py", "_zapisz_odmowe_kpir"): ("operacja", "{}.odmowa_kpir", None),
    ("uslugi/faktury.py", "_zdanie_nie_dokonczono"): ("slad", "{}.nie_dokonczono", None),
    ("uslugi/faktury.py", "nie_dokonczono_po_wysylce"): ("slad", "{}.nie_dokonczono", None),
    ("uslugi/faktury.py", "odswiez_pdf_po_zatwierdzeniu"): ("slad", "{}.nie_dokonczono", None),
    ("kpir/model.py", "_zapisz_wpis"): ("operacja", "{}", None),
    ("uslugi/edeklaracje.py", "_dziennik"): ("nazwa", "{}", None),
    ("uslugi/ordynacja.py", "_dziennik"): ("operacja_nazwa", "{}", None),
    ("uslugi/mail.py", "_zapisz_nieudana"): ("rodzaj", "{}.nieudana", None),
    ("uslugi/place.py", "_zapisz_deklaracje"): ("rodzaj", "{}_zapisany", "rodzaj"),
    ("rejestr_vat/przemieszczenia.py", "_anuluj_wiersz"): ("operacja_dziennika", "{}", "tabela"),
}

#: Miejsca, których nazwa nie da się ustalić: (plik, funkcja) -> nazwy, które mogą zapisać.
NIEJAWNE_OPERACJE: dict[tuple[str, str], tuple[str, ...]] = {
    ("kpir/srodki_trwale.py", "_zapisz_wartosc"): ("srodek_korekta_roznicy_kursowej", "srodek_korekta_roznicy_kursowej_zdjeta"),
    ("uslugi/dokumenty.py", "_zapisz_rozstrzygniecie"): ("duplikat_dokumentu_oznaczony", "duplikat_dokumentu_odrzucony"),
    ("ksef/rozstrzygnij.py", "zapisz_nr_ksef_wyslanej"): ("faktura_nr_ksef_z_sesji", "faktura_nr_ksef_reczny"),
    ("uslugi/jpk.py", "_zapisz_wynik_wysylki"): (
        "wysylka_jpk_v7m", "wysylka_jpk_v7k", "wysylka_jpk_v7m.dopytanie", "wysylka_jpk_v7k.dopytanie",
    ),
    ("uslugi/jpk.py", "_zamknij_probe_po_bledzie"): ("wysylka_jpk_v7m.odrzucona", "wysylka_jpk_v7k.odrzucona"),
    ("uslugi/ordynacja.py", "uniewaznij_wpis"): (
        "pelnomocnictwo_uniewazniono", "interpretacja_uniewazniono", "pismo_uniewazniono", "mdr_uniewazniono",
    ),
    ("uslugi/mail.py", "wyslij_wiadomosc"): (
        "podsumowanie_email_wyslane", "podsumowanie_email_wyslane.proba", "podsumowanie_email_wyslane.nieudana",
    ),
    ("uslugi/ustawienia.py", "zapisz_srodowisko_jednorazowe"): ("ksef_srodowisko_jednorazowe", "jpk_srodowisko_jednorazowe"),
    ("uslugi/zdarzenia_podmiotu.py", "zapisz_zdarzenie"): (
        "podmiot.zdarzenie.wpis_krs", "podmiot.zdarzenie.zbycie_udzialow", "podmiot.zdarzenie.zmiana_krs",
        "podmiot.zdarzenie.umowa_spolki", "podmiot.zdarzenie.uchwala_zatwierdzenia", "podmiot.zdarzenie.wykreslenie",
    ),
}

NIEJAWNE_ENCJE: dict[tuple[str, str], tuple[str, ...]] = {
    ("uslugi/jpk.py", "przenies_stare_upo_testowe"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/jpk.py", "zamknij_probe"): ("proba_wysylki_jpk", "proba_wysylki_jpk_v7k"),
    ("uslugi/jpk.py", "_zapisz_wynik_wysylki"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/jpk.py", "_zamknij_probe_po_bledzie"): ("jpk_v7m_wysylka", "jpk_v7k_wysylka"),
    ("uslugi/vat_kasowy.py", "cofnij_zaplate"): ("faktura_sprzedazy", "faktura_zakupu"),
    ("uslugi/dywidenda.py", "usun_wpis"): ("dywidenda", "odsetki_wspolnika"),
    ("uslugi/ordynacja.py", "_dziennik"): ("pelnomocnictwo", "interpretacja_indywidualna", "pismo_organu", "mdr_informacja"),
    ("uslugi/ordynacja.py", "uniewaznij_wpis"): ("pelnomocnictwo", "interpretacja_indywidualna", "pismo_organu", "mdr_informacja"),
    ("uslugi/mail.py", "_zapisz_nieudana"): ("mail", "faktura_sprzedazy"),
    ("uslugi/przeniesienie.py", "przepisz_sciezki"): (
        "faktura_zakupu", "remanent", "faktura_sprzedazy", "jpk_v7m_deklaracja", "jpk_v7m_wysylka", "dokument", "zlozenie",
        "jpk_v7k_deklaracja", "jpk_v7k_wysylka", "faktura_import", "vat_ue_informacja", "plik_oczekujacy",
        "wspolnik_zgloszenie", "proba_wysylki_jpk", "proba_wysylki_jpk_v7k",
    ),
}


def _slownik(plik: Path, nazwa: str) -> dict[str, str]:
    """Słownik z modułu odczytany przez `ast`, bez importu."""
    for wezel in ast.parse(plik.read_text(encoding="utf-8")).body:
        cel = wezel.target if isinstance(wezel, ast.AnnAssign) else None
        if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1:
            cel = wezel.targets[0]
        if isinstance(cel, ast.Name) and cel.id == nazwa and isinstance(wezel.value, ast.Dict):
            return {ast.literal_eval(k): ast.literal_eval(v) for k, v in zip(wezel.value.keys, wezel.value.values)}
    raise AssertionError(f"w {plik.name} nie ma słownika {nazwa}")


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


def _aliasy(drzewo: ast.Module) -> tuple[dict[str, str], dict[str, str]]:
    """Moduły zapisu (alias -> `dziennik`/`plik_wyniku`) i funkcje zapisu (nazwa w pliku -> oryginalna)."""
    moduly: dict[str, str] = {}
    funkcje: dict[str, str] = {}
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.ImportFrom) or not wezel.module:
            continue
        for alias in wezel.names:
            lokalna = alias.asname or alias.name
            if wezel.module == "eliczydlo.core" and alias.name in ("dziennik", "plik_wyniku"):
                moduly[lokalna] = alias.name
            elif wezel.module in MODUL_ZAPISU and alias.name in ZAPISY:
                funkcje[lokalna] = alias.name
    return moduly, funkcje


def _wywolania(wezel: ast.AST, fn: ast.FunctionDef | None) -> list[tuple[ast.Call, ast.FunctionDef | None]]:
    """Wywołania razem z najbliższą otaczającą `def` (None poza funkcjami)."""
    wynik: list[tuple[ast.Call, ast.FunctionDef | None]] = []
    for dziecko in ast.iter_child_nodes(wezel):
        if isinstance(dziecko, ast.Call):
            wynik.append((dziecko, fn))
        nowa = dziecko if isinstance(dziecko, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
        wynik.extend(_wywolania(dziecko, nowa))
    return wynik


def _przypisania(fn: ast.FunctionDef | None) -> dict[str, list[ast.expr]]:
    """Wartości zmiennych przypisanych w funkcji (pojedyncze nazwy, bez krotek)."""
    wynik: dict[str, list[ast.expr]] = {}
    for wezel in ast.walk(fn) if fn is not None else ():
        if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1 and isinstance(wezel.targets[0], ast.Name):
            wynik.setdefault(wezel.targets[0].id, []).append(wezel.value)
        elif isinstance(wezel, ast.AnnAssign) and isinstance(wezel.target, ast.Name) and wezel.value is not None:
            wynik.setdefault(wezel.target.id, []).append(wezel.value)
    return wynik


def _napisy(wezel: ast.expr | None, stale: dict[str, str], przyp: dict[str, list[ast.expr]], odwiedzone=frozenset()) -> set[str] | None:
    """Możliwe napisy wyrażenia, albo None, gdy nie da się ich ustalić statycznie."""
    if isinstance(wezel, ast.Constant) and isinstance(wezel.value, str):
        return {wezel.value}
    if isinstance(wezel, ast.Name):
        if wezel.id in stale:
            return {stale[wezel.id]}
        if wezel.id not in przyp or wezel.id in odwiedzone:
            return None
        wynik: set[str] = set()
        for wartosc in przyp[wezel.id]:
            czesc = _napisy(wartosc, stale, przyp, odwiedzone | {wezel.id})
            if czesc is None:
                return None
            wynik |= czesc
        return wynik
    if isinstance(wezel, ast.IfExp):
        a = _napisy(wezel.body, stale, przyp, odwiedzone)
        b = _napisy(wezel.orelse, stale, przyp, odwiedzone)
        return None if a is None or b is None else a | b
    if isinstance(wezel, ast.JoinedStr):
        wynik = {""}
        for czesc in wezel.values:
            if isinstance(czesc, ast.Constant):
                wynik = {w + czesc.value for w in wynik}
            elif isinstance(czesc, ast.FormattedValue):
                wartosci = _napisy(czesc.value, stale, przyp, odwiedzone)
                if wartosci is None:
                    return None
                wynik = {w + v for w in wynik for v in wartosci}
            else:
                return None
        return wynik
    return None


def _nazwa_zapisu(wywolanie: ast.Call, moduly: dict[str, str], funkcje: dict[str, str]) -> str | None:
    fun = wywolanie.func
    if isinstance(fun, ast.Name) and funkcje.get(fun.id) in ZAPISY:
        return funkcje[fun.id]
    if isinstance(fun, ast.Attribute) and isinstance(fun.value, ast.Name) and fun.value.id in moduly:
        return fun.attr if fun.attr in ZAPISY else None
    return None


def _argument(wywolanie: ast.Call, nazwa: str, pozycja: int | None) -> ast.expr | None:
    for slowo in wywolanie.keywords:
        if slowo.arg == nazwa:
            return slowo.value
    if pozycja is not None and len(wywolanie.args) > pozycja:
        return wywolanie.args[pozycja]
    return None


def _definicja(drzewo: ast.Module, nazwa: str) -> ast.FunctionDef | None:
    return next((w for w in ast.walk(drzewo) if isinstance(w, ast.FunctionDef) and w.name == nazwa), None)


def _opakowanie(wywolanie: ast.Call, rel: str) -> tuple[str, str] | None:
    fun = wywolanie.func
    nazwa = fun.id if isinstance(fun, ast.Name) else fun.attr if isinstance(fun, ast.Attribute) else None
    if nazwa is None:
        return None
    kandydaci = [k for k in OPAKOWANIA if k[1] == nazwa and (k[0] == rel or not nazwa.startswith("_"))]
    assert len(kandydaci) <= 1, f"niejednoznaczne opakowanie {nazwa}: {kandydaci}"
    return kandydaci[0] if kandydaci else None


def _skan():
    """Zwraca: operacje, encje, bazy zapisów próbnych, nieustalone miejsca operacji i encji (-> linia)."""
    drzewa = {p.relative_to(SRC).as_posix(): ast.parse(p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py"))}
    operacje: set[str] = set()
    encje: set[str] = set()
    proby: set[str] = set()
    niejawne_op: dict[tuple[str, str], int] = {}
    niejawne_enc: dict[tuple[str, str], int] = {}
    for rel, drzewo in drzewa.items():
        if rel in PRZEKAZNIKI:
            continue
        moduly, funkcje = _aliasy(drzewo)
        stale = _stale(drzewo)
        for wywolanie, fn in _wywolania(drzewo, None):
            przyp = _przypisania(fn)
            fn_nazwa = fn.name if fn is not None else "<modul>"
            # Argument, który jest parametrem opakowania, dostaje nazwę od jego wołających, więc tu go nie zgłaszam.
            deklarowane: set[str] = set()
            if fn is not None and (rel, fn.name) in OPAKOWANIA:
                op_par, _, enc_par = OPAKOWANIA[(rel, fn.name)]
                deklarowane = {op_par} | ({enc_par} if enc_par else set())

            def zbierz(wezel, zbior, niejawne, formatuj):
                if wezel is None:
                    return
                napisy = _napisy(wezel, stale, przyp)
                if napisy is not None:
                    zbior.update(formatuj(n) for n in napisy)
                    return
                nazwy = {n.id for n in ast.walk(wezel) if isinstance(n, ast.Name)}
                if not (nazwy and nazwy <= deklarowane):
                    niejawne.setdefault((rel, fn_nazwa), wywolanie.lineno)

            nazwa = _nazwa_zapisu(wywolanie, moduly, funkcje)
            if nazwa is not None:
                pozycje = (None, None) if nazwa == "zapisz_wpis_z_plikiem" else (1, 2)
                zbierz(_argument(wywolanie, "operacja", pozycje[0]), operacje, niejawne_op, lambda n: n)
                zbierz(_argument(wywolanie, "encja", pozycje[1]), encje, niejawne_enc, lambda n: n)
                if nazwa == "zapisz_probe":
                    zbierz(_argument(wywolanie, "operacja", 1), proby, niejawne_op, lambda n: n)
                continue
            klucz = _opakowanie(wywolanie, rel)
            if klucz is None:
                continue
            op_par, szablon, enc_par = OPAKOWANIA[klucz]
            definicja = _definicja(drzewa[klucz[0]], klucz[1])
            if definicja is None:
                continue
            pozycyjne = [a.arg for a in definicja.args.posonlyargs + definicja.args.args]
            przypisane = {nazwa_par: wezel for nazwa_par, wezel in zip(pozycyjne, wywolanie.args)}
            przypisane.update({s.arg: s.value for s in wywolanie.keywords if s.arg})
            zbierz(przypisane.get(op_par), operacje, niejawne_op, lambda n: szablon.format(n))
            if enc_par:
                zbierz(przypisane.get(enc_par), encje, niejawne_enc, lambda n: n)
    return operacje, encje, proby, niejawne_op, niejawne_enc


def _ma_nazwe(operacja: str, nazwy: dict[str, str], nieudane: dict[str, str]) -> bool:
    """Ta sama reguła co `opis_operacji`: sufiks `.nieudana` bierze nazwę podstawy albo pełne zdanie."""
    if operacja.endswith(".nieudana"):
        podstawa = operacja.removesuffix(".nieudana")
        return podstawa in nazwy or podstawa in nieudane
    return operacja in nazwy


def test_kazda_zapisana_operacja_i_encja_ma_polska_nazwe():
    operacje, encje, _, niejawne_op, niejawne_enc = _skan()
    nazwy_op = _slownik(HISTORIA, "OPISY_OPERACJI")
    nazwy_enc = _slownik(HISTORIA, "ETYKIETY_ENCJI")
    nieudane = _slownik(HISTORIA, "OPISY_NIEUDANYCH")
    wszystkie_op = operacje | {n for nazwy in NIEJAWNE_OPERACJE.values() for n in nazwy}
    wszystkie_enc = encje | {n for nazwy in NIEJAWNE_ENCJE.values() for n in nazwy}
    problemy = [f"operacja bez nazwy: {o}" for o in sorted(wszystkie_op) if not _ma_nazwe(o, nazwy_op, nieudane)]
    problemy += [f"encja bez nazwy: {e}" for e in sorted(wszystkie_enc) if e not in nazwy_enc]
    for (plik, funkcja), linia in sorted(niejawne_op.items()):
        if (plik, funkcja) not in NIEJAWNE_OPERACJE:
            problemy.append(f"{plik}:{linia} w {funkcja}: operacja nie jest ustalona statycznie, dopisz do NIEJAWNE_OPERACJE")
    for (plik, funkcja), linia in sorted(niejawne_enc.items()):
        if (plik, funkcja) not in NIEJAWNE_ENCJE:
            problemy.append(f"{plik}:{linia} w {funkcja}: encja nie jest ustalona statycznie, dopisz do NIEJAWNE_ENCJE")
    problemy += [f"NIEJAWNE_OPERACJE {k}: nie ma takiego miejsca w kodzie" for k in NIEJAWNE_OPERACJE if k not in niejawne_op]
    problemy += [f"NIEJAWNE_ENCJE {k}: nie ma takiego miejsca w kodzie" for k in NIEJAWNE_ENCJE if k not in niejawne_enc]
    problemy += [f"OPAKOWANIA {k}: brak definicji funkcji" for k in OPAKOWANIA if _definicja(_drzewo(k[0]), k[1]) is None]
    assert not problemy, "\n".join(problemy)


def _drzewo(rel: str) -> ast.Module:
    return ast.parse((SRC / rel).read_text(encoding="utf-8"))


def test_nieudane_zapisy_maja_pelne_zdanie_albo_przedrostek():
    """Baza każdego zapisu próbnego i każda nazwa z `.nieudana` mają wpis w `OPISY_NIEUDANYCH`."""
    operacje, _, proby, _, _ = _skan()
    wszystkie = operacje | {n for nazwy in NIEJAWNE_OPERACJE.values() for n in nazwy}
    nieudane = _slownik(HISTORIA, "OPISY_NIEUDANYCH")
    bazy = proby | {o.removesuffix(".nieudana") for o in wszystkie if o.endswith(".nieudana")}
    brak = sorted(b for b in bazy if b not in nieudane)
    assert not brak, f"brak pełnego zdania w OPISY_NIEUDANYCH: {brak}"


def test_zbieracz_rozpoznaje_warianty_i_znane_nazwy():
    operacje, encje, _, _, _ = _skan()
    assert "faktura_zaksiegowanie" in operacje
    assert "faktura_sprzedazy" in encje
    assert "faktura_zaksiegowanie.odmowa_kpir" in operacje  # opakowanie z literału wołającego
    assert "faktura_email_wyslana.nieudana" in operacje  # opakowanie z sufiksem
    assert "zastapienie_polityki_rachunkowosci" in operacje  # zmienna przypisana w funkcji
    assert "backup_testuj_odtworzenie.nieudana" in operacje  # f-string ze stałą modułu
    assert "faktura_proba_rozstrzygnieta_recznie" in operacje  # `a if w else b`


def test_rodzaje_zdarzen_spolki_maja_nazwy():
    rodzaje = _slownik(ZDARZENIA_PODMIOTU, "RODZAJE")
    nazwy = _slownik(HISTORIA, "OPISY_OPERACJI")
    brak = [f"podmiot.zdarzenie.{r}" for r in rodzaje if f"podmiot.zdarzenie.{r}" not in nazwy]
    assert not brak, f"rodzaje zdarzeń bez nazwy: {brak}"


def test_rozne_operacje_nie_maja_tego_samego_napisu():
    grupy: dict[str, list[str]] = {}
    for klucz, napis in _slownik(HISTORIA, "OPISY_OPERACJI").items():
        grupy.setdefault(napis, []).append(klucz)
    powtorki = {n: k for n, k in grupy.items() if len(k) > 1 and n not in DOPUSZCZONE_DUPLIKATY}
    assert not powtorki, f"ten sam napis dla różnych operacji: {powtorki}"


def test_wycofanie_zakupu_spoza_ksef_nie_nazywa_importu_dostawa_ani_art_17():
    """Ten sam wpis historii obejmuje wycofanie importu usług i dostawy z art. 17, więc napis nie mówi o żadnym z nich z osobna."""
    nazwy = _slownik(HISTORIA, "OPISY_OPERACJI")
    assert "art. 17" not in nazwy["faktura_zakupu_wycofana_art17"]
    assert "dostaw" not in nazwy["rejestr_vat.dostawa_art17_anulowanie"]
