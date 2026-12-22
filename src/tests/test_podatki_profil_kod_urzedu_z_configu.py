"""Testy: kod urzędu skarbowego z `config.toml` w
`podatki.profil.kod_urzedu_dla_okresu` — gałąź zapasowa (brak profilu na
okres) odmawia kodu spoza wykazu urzędów skarbowych (`KonfiguracjaError`),
zamiast wysłać JPK do urzędu, którego program nie zna. Wykaz bierze z
katalogu `[sciezki] xsd` tej konfiguracji, więc kod, który jest tylko
w podstawionym pliku MF, przechodzi. Nazwa odbiorcy przelewu
(`uslugi.podatki.odbiorca_urzedu_skarbowego`) chodzi do TEGO SAMEGO
wykazu — inaczej odmowa JPK i nazwa na przelewie mówiłyby o dwóch
różnych źródłach.

Profil zapisany w bazie (kartoteka) ZOSTAJE źródłem nadrzędnym: kod spoza
wykazu z profilu wraca bez odmowy, bo profil ma własne ostrzeżenie o
niezgodności nazwy (`uslugi.podatki._ostrzezenia_urzedu_profilu`).

Konfigurację i bazę budują te same fixture'y co
`tests/test_podatki_profil_okres_i_pierwszenstwo.py`."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil
from eliczydlo.uslugi import podatki as uslugi_podatki

# Okres testowy: styczeń 2026 (pierwszy=01-01, ostatni=01-31).
_PIERWSZY = date(2026, 1, 1)
_OSTATNI = date(2026, 1, 31)
_WYTWORZENIE = date(2026, 2, 20)

#: Kod czterocyfrowy, którego nie ma w pliku MF (pierwszy kod w pliku to
#: `0202`; sprawdzane w `tests/test_podatki_urzedy.py`).
_KOD_SPOZA_WYKAZU = "9999"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz(conn, **nadpisz) -> int:
    pola = dict(
        obowiazuje_od=_PIERWSZY,
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return profil.zapisz(conn, **pola)


def _cfg(tmp_path: Path, *, kod_urzedu: str, sciezki: dict[str, str] | None = None) -> Konfiguracja:
    dane_surowe: dict = {"jpk": {"kod_urzedu_skarbowego": kod_urzedu}}
    if sciezki is not None:
        dane_surowe["sciezki"] = sciezki
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane_surowe)


def _kod_urzedu(cfg: Konfiguracja, conn) -> str:
    return profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=_PIERWSZY,
        ostatni_dzien_okresu=_OSTATNI,
        data_wytworzenia=_WYTWORZENIE,
    )


#: Mały XSD o strukturze pliku MF z fikcyjnym kodem `0000`, którego pakowany
#: plik nie zna — jedyny sposób, by kod z configu był znany WYŁĄCZNIE
#: w podstawionym katalogu.
_XSD_PODSTAWIONY = """<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:kus="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/" xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/" elementFormDefault="qualified">
\t<xsd:simpleType name="TKodUS">
\t\t<xsd:restriction base="xsd:string">
\t\t\t<xsd:enumeration value="0000">
\t\t\t\t<xsd:annotation>
\t\t\t\t\t<xsd:documentation>URZĄD TESTOWY W TESTOWIE</xsd:documentation>
\t\t\t\t</xsd:annotation>
\t\t\t</xsd:enumeration>
\t\t</xsd:restriction>
\t</xsd:simpleType>
</xsd:schema>
"""


def test_kod_z_configu_spoza_wykazu_i_brak_profilu_odmawia(tmp_path, conn):
    """MUTACJA-DOWOD: usunięcie odmowy w `kod_urzedu_dla_okresu` (powrót
    do `return cfg.kod_urzedu_skarbowego`) daje `"9999"` i czerwieni ten
    test. Komunikat nazywa pole, kod w cudzysłowie i wykaz, i mówi, co
    zrobić."""
    cfg = _cfg(tmp_path, kod_urzedu=_KOD_SPOZA_WYKAZU)

    with pytest.raises(KonfiguracjaError) as blad:
        _kod_urzedu(cfg, conn)

    komunikat = str(blad.value)
    assert "config.toml [jpk] kod_urzedu_skarbowego" in komunikat
    assert f'"{_KOD_SPOZA_WYKAZU}"' in komunikat
    assert "wykaz" in komunikat
    assert "podatki.gov.pl/urzedy-skarbowe/" in komunikat
    assert "podatki urzedy --szukaj" in komunikat


def test_kod_z_configu_z_wykazu_i_brak_profilu_przechodzi(tmp_path, conn):
    cfg = _cfg(tmp_path, kod_urzedu="0202")

    assert _kod_urzedu(cfg, conn) == "0202"


def test_kod_z_profilu_spoza_wykazu_przechodzi_bez_odmowy(tmp_path, conn):
    """Ścieżka kartoteki BEZ zmian: profil to dane wpisane ręcznie przez
    właściciela (z nazwą i adresem), więc kod spoza wykazu z profilu wraca
    tak jak dotąd — odmowa dotyczy wyłącznie kodu z `config.toml`."""
    _zapisz(conn, kod_urzedu_skarbowego=_KOD_SPOZA_WYKAZU)
    cfg = _cfg(tmp_path, kod_urzedu="0202")

    assert _kod_urzedu(cfg, conn) == _KOD_SPOZA_WYKAZU


def test_kod_z_configu_znam_tylko_w_podstawionym_xsd_przechodzi(tmp_path, conn):
    """MUTACJA-DOWOD: odmowa sprawdzająca kod z configu wobec pakowanego
    `WYKAZ` (zamiast `wykaz_dla(cfg)`) czerwieni ten test — `0000` nie
    jest w pakowanym pliku MF, jest w podstawionym."""
    katalog = tmp_path / "xsd-podstawione"
    katalog.mkdir()
    (katalog / "KodyUrzedowSkarbowych_v8-0E.xsd").write_text(_XSD_PODSTAWIONY, encoding="utf-8")
    cfg = _cfg(tmp_path, kod_urzedu="0000", sciezki={"xsd": "xsd-podstawione"})

    assert _kod_urzedu(cfg, conn) == "0000"

    # Kontrola założenia: ten sam kod bez podstawionego katalogu jest
    # odmową — czyli to podstawiony plik go rozpoznał, nie przypadek.
    with pytest.raises(KonfiguracjaError, match='"0000"'):
        _kod_urzedu(_cfg(tmp_path, kod_urzedu="0000"), conn)


def test_nazwa_odbiorcy_przelewu_chodzi_do_tego_samego_wykazu_co_odmowa(tmp_path, conn):
    """MUTACJA-DOWOD: powrót w `uslugi.podatki.odbiorca_urzedu_skarbowego`
    do `podatki_urzedy.znajdz(kod)` (pakowany `WYKAZ`) daje komunikat
    „kod 0000 — brak w wykazie” i czerwieni ten test."""
    katalog = tmp_path / "xsd-podstawione"
    katalog.mkdir()
    (katalog / "KodyUrzedowSkarbowych_v8-0E.xsd").write_text(_XSD_PODSTAWIONY, encoding="utf-8")
    cfg = _cfg(tmp_path, kod_urzedu="0000", sciezki={"xsd": "xsd-podstawione"})

    odbiorca = uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=_PIERWSZY,
        ostatni_dzien_okresu=_OSTATNI,
        data_wytworzenia=_WYTWORZENIE,
    )

    assert odbiorca == "URZĄD TESTOWY W TESTOWIE"


def test_start_w_srodku_miesiaca_bierze_urzad_z_profilu_a_nie_z_configu(tmp_path, conn):
    """JDG od 15.03.2026 z profilem od tego dnia (art. 18 Ordynacji podatkowej: urząd z dnia rozpoczęcia).
    Marzec nie ma profilu od 1. do 14. dnia. Przed poprawką okres brał kod z configu, tu spoza wykazu,
    więc odmawiał. Po poprawce pierwszy dzień okresu to 15.03 i wygrywa profil: kod 1435."""
    _zapisz(conn, obowiazuje_od=date(2026, 3, 15), kod_urzedu_skarbowego="1435")
    cfg = _cfg(tmp_path, kod_urzedu=_KOD_SPOZA_WYKAZU)

    kod = profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(2026, 3, 1),
        ostatni_dzien_okresu=date(2026, 3, 31),
        data_wytworzenia=date(2026, 4, 20),
    )

    assert kod == "1435"


def test_profil_na_pierwszy_dzien_a_bez_profilu_na_wytworzenie_odmawia_zamiast_configu(tmp_path, conn):
    """Profil 1.01-31.01 (kod 1435) obejmuje pierwszy dzień okresu, ale wytworzenie 20.02 nie ma
    żadnego profilu. Config (0202, z wykazu) jest źródłem zapasowym tylko wtedy, gdy profil nie
    obejmuje żadnego z rozstrzygających dni, więc program odmawia i nie wysyła pliku z kodem configu.
    Przed poprawką zwracało "0202"."""
    _zapisz(conn, obowiazuje_od=_PIERWSZY, obowiazuje_do=_OSTATNI, kod_urzedu_skarbowego="1435")
    cfg = _cfg(tmp_path, kod_urzedu="0202")

    with pytest.raises(PodatkiError, match="Żaden profil podatkowy nie obejmuje dnia 2026-02-20"):
        _kod_urzedu(cfg, conn)
