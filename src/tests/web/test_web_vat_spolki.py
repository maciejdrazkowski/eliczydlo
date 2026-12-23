"""Kartoteka statusu VAT spółki na stronie „VAT i JPK” (tor ksiąg handlowych).

Strona i CLI `vat-spolki` idą przez tę samą usługę (`uslugi.vat_spolki`): wiersz,
który strona pokazuje po zapisie z formularza, jest dokładnie wierszem `vat-spolki lista`.
Brak kartoteki: strona mówi, że obowiązuje status z configu, a zdanie składa usługa.
JDG nie dostaje sekcji, a zapis od JDG to odmowa usługi, zanim cokolwiek zapisze.

MUTACJA-DOWOD: w `web/trasy/vat_jpk.py::ustal_kartoteke_spolki` zamiana
`obowiazuje_od_tekst` na stałą datę → czerwony
`test_zapis_na_stronie_jest_ten_sam_wiersz_co_w_cli`. Po cofnięciu zielono.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN

#: Od dnia rozpoczęcia spółki, żeby okres obejmował dzień dzisiejszy (CLI i strona liczą status na dziś).
OD = "2026-01-01"


@pytest.fixture
def forma_prawna() -> str:
    return "sp_zoo"


def _post(
    klient,
    csrf,
    *,
    od: str = OD,
    status: str = "czynny",
    podstawa: str = "VAT-R przyjęty 20.02.2027",
    czestotliwosc: str = "miesieczna",
    metoda: str = "nie",
):
    return klient.post(
        "/vat-jpk/spolka/ustal",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "obowiazuje_od": od,
            "status_vat": status,
            "podstawa": podstawa,
            "czestotliwosc_jpk": czestotliwosc,
            "metoda_kasowa": metoda,
        },
    )


def _cli(podmiot_web: Path, *argv: str) -> int:
    return main(["--config", str(podmiot_web), *argv])


def _wiersz_na_stronie(od: str, do: str, status: str, jpk: str, metoda: str) -> str:
    """Wiersz tabeli kartoteki tak, jak go rysuje makro `tabela` (kolejność kolumn ze strony)."""
    return (
        f'<td data-label="Obowiązuje od">{od}</td>'
        f'<td data-label="Obowiązuje do">{do}</td>'
        f'<td data-label="Status VAT">{status}</td>'
        f'<td data-label="JPK">{jpk}</td>'
        f'<td data-label="Metoda kasowa">{metoda}</td>'
    )


@pokrywa_mutacje("ustal_kartoteke_vat_spolki")
def test_zapis_na_stronie_jest_ten_sam_wiersz_co_w_cli(klient, csrf_sesji, podmiot_web, capsys):
    odp = _post(klient, csrf_sesji)

    assert odp.status_code == 200
    assert "Zapisano kartotekę statusu VAT spółki" in odp.text
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    wyjscie = capsys.readouterr().out.strip().splitlines()
    assert wyjscie[0] == "2026-01-01 — nadal: czynny, JPK miesięczna, metoda kasowa: nie"
    assert wyjscie[1].startswith("Status VAT na dziś: czynny. Źródło: kartoteka")
    strona = klient.get("/vat-jpk").text
    assert _wiersz_na_stronie("2026-01-01", "nadal", "czynny", "miesięczna", "nie") in strona


def test_bez_kartoteki_strona_mowi_ze_obowiazuje_status_z_configu(klient, csrf_sesji):
    strona = klient.get("/vat-jpk").text

    assert (
        "Kartoteki statusu VAT spółki na dziś nie ma, więc obowiązuje status z config.toml"
        in strona
    )
    assert "Status VAT na dziś: niezarejestrowany." in strona


def test_strona_spolki_ze_statusem_nieustalonym_mowi_to_samo_co_okno(klient, csrf_sesji, monkeypatch):
    """Spółka bez wpisu obejmującego dziś: baner ma ten sam tekst co okno i odsyła do kartoteki statusu VAT spółki,
    która leży na tej stronie. Rady o profilu podatkowym spółka nie dostaje, bo tego ekranu nie ma."""
    monkeypatch.setattr(polecenia, "pobierz_status_vat_biezacy", lambda *a, **k: "nieustalony")

    strona = klient.get("/vat-jpk").text

    assert "Status VAT spółki jest nieustalony" in strona
    assert "„Kartotekę statusu VAT spółki” niżej na tym ekranie." in strona
    assert "Jeśli brakuje profilu podatkowego, uzupełnij go." not in strona


def test_formularz_statusu_ma_wymagane_przelaczniki(klient, csrf_sesji):
    strona = klient.get("/vat-jpk").text
    poczatek = strona.index('id="naglowek-vat-spolki"')
    sekcja = strona[poczatek : strona.index("</section>", poczatek)]

    # Dwa formularze, każdy z trzema przełącznikami statusu: zapis od daty i poprawa wpisu.
    granica = sekcja.index("/vat-jpk/spolka/popraw")
    radia_zapisu = re.findall(r'<input type="radio"[^>]*>', sekcja[:granica])
    radia_poprawy = re.findall(r'<input type="radio"[^>]*>', sekcja[granica:])
    assert len(radia_zapisu) == 3 and len(radia_poprawy) == 3
    assert all(" required" in r for r in radia_zapisu + radia_poprawy)


def test_data_w_zlym_formacie_to_odmowa_bez_zapisu(klient, csrf_sesji, podmiot_web, capsys):
    odp = _post(klient, csrf_sesji, od="2027-13-01")

    assert "komunikat-blad" in odp.text
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert "jest pusta" in capsys.readouterr().out


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_nie_widzi_kartoteki_i_nie_zapisze_jej(klient, csrf_sesji, podmiot_web, capsys):
    strona = klient.get("/vat-jpk").text
    assert "Kartoteka statusu VAT spółki" not in strona

    odp = _post(klient, csrf_sesji)

    assert "komunikat-blad" in odp.text
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "lista") == 1
    assert "ODMOWA" in capsys.readouterr().out


@pokrywa_mutacje("popraw_kartoteke_vat_spolki")
def test_poprawa_na_stronie_zmienia_wiersz_jak_w_cli(klient, csrf_sesji, podmiot_web, capsys):
    _post(klient, csrf_sesji, status="czynny")
    capsys.readouterr()

    odp = klient.post(
        "/vat-jpk/spolka/popraw",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "obowiazuje_od": OD,
            "status_vat": "zwolniony",
            "podstawa": "zwolnienie z art. 113",
            "powod": "wpisano czynny zamiast zwolnionego",
        },
    )

    assert odp.status_code == 200
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    wyjscie = capsys.readouterr().out.strip().splitlines()
    assert wyjscie[0] == "2026-01-01 — nadal: zwolniony, JPK —, metoda kasowa: —"


@pokrywa_mutacje("popraw_kartoteke_vat_spolki")
def test_poprawa_po_odmowie_bez_powodu_poprawiony_wpis_z_tym_samym_tokenem_zmienia_wiersz(
    klient, csrf_sesji, podmiot_web, capsys
):
    """Pusty powód to odmowa przed zapisem, więc ten sam token wykonuje poprawioną korektę. Ponowne wysłanie tych
    samych danych nie zmienia wiersza jeszcze raz."""
    _post(klient, csrf_sesji, status="czynny")
    capsys.readouterr()
    token = "token-vat-spolki-popraw-po-odmowie-0123"
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "obowiazuje_od": OD,
        "status_vat": "zwolniony",
        "podstawa": "zwolnienie z art. 113",
    }

    odmowa = klient.post("/vat-jpk/spolka/popraw", data={**dane, "powod": ""})
    assert "komunikat-blad" in odmowa.text, odmowa.text
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert capsys.readouterr().out.strip().splitlines()[0] == "2026-01-01 — nadal: czynny, JPK miesięczna, metoda kasowa: nie"

    poprawka = klient.post(
        "/vat-jpk/spolka/popraw", data={**dane, "powod": "wpisano czynny zamiast zwolnionego"}
    )
    assert poprawka.status_code == 200 and "komunikat-blad" not in poprawka.text, poprawka.text
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert capsys.readouterr().out.strip().splitlines()[0] == "2026-01-01 — nadal: zwolniony, JPK —, metoda kasowa: —"

    klient.post("/vat-jpk/spolka/popraw", data={**dane, "powod": "wpisano czynny zamiast zwolnionego"})
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert capsys.readouterr().out.strip().splitlines()[0] == "2026-01-01 — nadal: zwolniony, JPK —, metoda kasowa: —"


def test_poprawa_po_odmowie_wykonuje_sie_tym_samym_tokenem(klient, csrf_sesji, podmiot_web, capsys):
    """Poprawa wpisu z datą, przy której kartoteki nie ma, to odmowa przed zapisem. Poprawiona data z tym samym
    tokenem wykonuje poprawę, a nie wraca stara odmowa. Bez zwolnienia tokenu formularz nie mógł się naprawić."""
    _post(klient, csrf_sesji, status="czynny")
    poprawka = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "status_vat": "zwolniony",
        "podstawa": "zwolnienie z art. 113",
        "powod": "wpisano czynny zamiast zwolnionego",
    }

    zla = klient.post("/vat-jpk/spolka/popraw", data={**poprawka, "obowiazuje_od": "2025-06-01"})
    assert "komunikat-blad" in zla.text

    dobra = klient.post("/vat-jpk/spolka/popraw", data={**poprawka, "obowiazuje_od": OD})
    assert dobra.status_code == 200 and "Poprawiono wpis kartoteki" in dobra.text
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert capsys.readouterr().out.splitlines()[0] == "2026-01-01 — nadal: zwolniony, JPK —, metoda kasowa: —"


def test_cli_popraw_zmienia_wiersz_kartoteki(podmiot_web, capsys):
    assert _cli(
        podmiot_web, "vat-spolki", "ustal", "--od", OD, "--status-vat", "czynny", "--podstawa", "VAT-R",
        "--czestotliwosc-jpk", "miesieczna", "--metoda-kasowa", "nie",
    ) == 0
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "popraw", "--od", OD, "--status-vat", "zwolniony", "--podstawa", "art. 113", "--powod", "wpisano czynny") == 0
    capsys.readouterr()
    assert _cli(podmiot_web, "vat-spolki", "lista") == 0
    assert capsys.readouterr().out.splitlines()[0] == "2026-01-01 — nadal: zwolniony, JPK —, metoda kasowa: —"


@pytest.fixture
def spolka_czynna_bez_kartoteki(podmiot_web: Path) -> Path:
    """Config spółki ze statusem „czynny” i bez kartoteki statusu VAT: JPK się należy, a metody nie ma skąd wziąć.

    Z „niezarejestrowany” program mówi „VAT nie dotyczy” i nie ma czego radzić. Config czyta się przy budowie klienta,
    więc fixture musi stać przed `klient` w argumentach testu."""
    tekst = podmiot_web.read_text(encoding="utf-8")
    nowy = tekst.replace('status_vat = "niezarejestrowany"', 'status_vat = "czynny"')
    assert nowy != tekst
    podmiot_web.write_text(nowy, encoding="utf-8")
    return podmiot_web


def test_strona_spolki_bez_kartoteki_pokazuje_rade_z_kartoteki(spolka_czynna_bez_kartoteki, klient, csrf_sesji):
    """Spółka bez kartoteki za miesiąc bez metody: strona odpowiada 200, a wysyłka dostaje radę z kartoteki statusu VAT
    spółki. Profilu podatkowego spółka nie ma, więc strona go nie wymienia."""
    odp = klient.get("/vat-jpk", params={"okres": "2026-03"})

    assert odp.status_code == 200
    assert "Metoda rozliczenia VAT nieznana: kartoteka statusu VAT spółki nie rozstrzyga metody JPK za wybrany okres" in odp.text
    assert "vat-spolki ustal" in odp.text
    assert "profil podatkowy" not in odp.text


def test_strona_spolki_z_metoda_za_okres_nie_liczy_rady(klient, csrf_sesji, monkeypatch):
    """Kartoteka z metodą miesięczną obejmuje okres: strona odpowiada 200, nie pokazuje braku metody i nie liczy rady.

    Rada jest podmieniona na funkcję rzucającą wyjątek, więc test pada, gdy trasa woła ją także przy okresie z metodą.
    MUTACJA-DOWOD: usunięcie warunku `stan == "nieznana"` przed `brak_metody` w `web/trasy/vat_jpk.py` zaczerwienia ten test."""
    assert _post(klient, csrf_sesji).status_code == 200

    def rada_nie_powinna_byc_liczona(*args, **kwargs):
        raise AssertionError("rada braku metody policzona za okres z metodą")

    monkeypatch.setattr(polecenia, "rada_braku_metody_spolki", rada_nie_powinna_byc_liczona)
    odp = klient.get("/vat-jpk", params={"okres": "2026-03"})

    assert odp.status_code == 200
    assert "Metoda rozliczenia VAT nieznana" not in odp.text


def test_strona_spolki_bez_vat_mowi_o_kartotece_a_nie_o_profilu(klient, csrf_sesji):
    """Spółka niezarejestrowana w VAT: zdanie „VAT nie dotyczy” wskazuje kartotekę statusu VAT spółki, a profilu
    podatkowego spółka nie ma.

    MUTACJA-DOWOD: `tekst_vat_nie_dotyczy` zwracające `TEKST_VAT_NIE_DOTYCZY` także dla spółki daje zdanie o profilu i test jest czerwony."""
    odp = klient.get("/vat-jpk", params={"okres": "2026-03"})

    assert odp.status_code == 200
    assert podatki_profil.TEKST_VAT_NIE_DOTYCZY_SPOLKI in odp.text
    assert "profil podatkowy" not in odp.text


@pytest.mark.parametrize("okres", ["2026-13", "2026-00", "rok-miesiac"])
def test_strona_spolki_zly_okres_nie_konczy_sie_bledem_500(klient, csrf_sesji, okres):
    """Zły okres w zapytaniu to odmowa 400 z komunikatem, nie wyjątek serwera (500)."""
    odp = klient.get("/vat-jpk", params={"okres": okres})

    assert odp.status_code == 400
