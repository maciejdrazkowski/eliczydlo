"""Ekran `dokumenty` na stronie: odczyt równy adapterowi okna i
cztery akcje lokalne z dowodem skutku w bazie i jednym skutkiem na
token. Oba tory ksiąg (JDG, sp. z o.o.): ekran jest w obu.

MUTACJA-DOWOD: w `web/trasy/dokumenty.py::oznacz_duplikat`
wiersz `sprawdz_potwierdzenie` zamieniony na `pass` → czerwony
`test_oznacz_duplikat_wymaga_pisemnego_potwierdzenia`; po cofnięciu
zielony (`git grep MUTACJA-DOWOD` wskazuje wyłącznie ten opis).
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.kpir import srodki_trwale
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje

OKRES = "2026-10"
TOKEN = "token-dokumenty-0123456789abcdef"
DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])


def _dokument(conn, *, numer: str, data: str | None, kwota: str | None = None, rodzaj: str = "faktura_zakupu") -> int:
    kursor = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, kwota_brutto, "
        "hash_sha256, sciezka, zrodlo) VALUES (?, ?, '1111111111', ?, ?, ?, ?, 'recznie')",
        (rodzaj, numer, data, kwota, f"hash-{numer}-{kwota}", f"dane/{numer}-{kwota}.pdf"),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _wiersz(ustawienia, sql: str, parametry: tuple = ()) -> tuple:
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        wiersz = conn.execute(sql, parametry).fetchone()
        return tuple(wiersz) if wiersz is not None else ()
    finally:
        conn.close()


def _liczba(ustawienia, sql: str, parametry: tuple = ()) -> int:
    return int(_wiersz(ustawienia, sql, parametry)[0])


@DWA_TORY
def test_odczyt_zgodny_z_adapterem_okna(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    brak_daty = _dokument(baza_ksiegowa, numer="FZ/1", data=None)
    brak_powiazania = _dokument(baza_ksiegowa, numer="FZ/2", data="2026-10-05")
    a = _dokument(baza_ksiegowa, numer="DUP/1", data="2026-10-07", kwota="100.00")
    b = _dokument(baza_ksiegowa, numer="DUP/1", data="2026-10-07", kwota="150.00")

    odp = klient.get(f"/dokumenty?okres={OKRES}")
    assert odp.status_code == 200, odp.text

    kontekst = kontekst_testowy("odczyt dokumentów")
    lezace = polecenia.pobierz_dokumenty_lezace(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert {d.id for d in lezace} >= {brak_daty, brak_powiazania, a, b}
    for dokument in lezace:
        stan = "Brak daty" if not dokument.data_dokumentu else "Brak powiązania"
        # wiersz leżący: numer i stan z TEJ SAMEJ listy co w oknie
        assert re.search(rf"<td data-label=\"Stan\">{stan}</td>\s*<td data-label=\"Rodzaj\">{dokument.rodzaj}</td>\s*"
                         rf"<td data-label=\"Numer\">{re.escape(dokument.numer_dokumentu or '')}</td>", odp.text)

    pary = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
        ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst
    )
    assert len(pary) == 1
    assert f"DUPLIKAT {pary[0][0].id} {pary[0][1].id}" in odp.text or f"DUPLIKAT {pary[0][1].id} {pary[0][0].id}" in odp.text

    stan_okresu = polecenia.pobierz_stan_rozliczenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst)
    problemy = stan_okresu.kroki[0].problemy
    assert len(re.findall(r"<tr>\s*<td data-label=\"Priorytet\"", odp.text)) == len(problemy)


@DWA_TORY
def test_wybor_miesiaca_to_zakladki_bez_pola_i_przycisku_pokaz(klient, csrf_sesji, forma_prawna):
    html = klient.get(f"/dokumenty?okres={OKRES}").text
    assert "Pokaż" not in html and 'name="okres"' not in html
    assert 'title="październik 2026" aria-label="październik 2026" aria-current="page"' in html
    assert 'href="?okres=2026-03"' in html and 'href="?okres=2025-10"' in html
    html = klient.get("/dokumenty?okres=2026-03").text
    assert 'title="marzec 2026" aria-label="marzec 2026" aria-current="page"' in html


def test_zly_okres_to_400(klient, csrf_sesji):
    assert klient.get("/dokumenty?okres=2026-13").status_code == 400
    assert klient.get("/dokumenty?okres=abc").status_code == 400


@pokrywa_mutacje("ustaw_date_dokumentu")
@DWA_TORY
def test_ustaw_date_zapisuje_date_i_dziennik_jeden_raz_na_token(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    dokument = _dokument(baza_ksiegowa, numer="FZ/10", data=None)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument), "data_dokumentu": "2026-10-09"}
    przed = _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_data_zmieniona'")

    pierwszy = klient.post("/dokumenty/ustaw-date", data=dane)
    drugi = klient.post("/dokumenty/ustaw-date", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("2026-10-09",)
    po = _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_data_zmieniona'")
    assert po == przed + 1
    assert "nic nie zapisano drugi raz" in drugi.text


def test_ustaw_date_odmowa_uslugi_to_400_i_nic_nie_zmienia(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    dokument = _dokument(baza_ksiegowa, numer="FZ/11", data=None)
    odp = klient.post(
        "/dokumenty/ustaw-date",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument), "data_dokumentu": "to-nie-data"},
    )
    assert odp.status_code == 400, odp.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == (None,)


@pokrywa_mutacje("powiaz_dokument_z_encja")
@DWA_TORY
def test_powiaz_ustawia_encje_w_bazie(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    dokument = _dokument(baza_ksiegowa, numer="FZ/20", data="2026-10-02")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek testowy",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "dokument_id": str(dokument),
        "encja_typ": "srodek_trwaly",
        "encja_id": str(srodek),
    }
    pierwszy = klient.post("/dokumenty/powiaz", data=dane)
    drugi = klient.post("/dokumenty/powiaz", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (
        "srodek_trwaly",
        srodek,
    )
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_powiazany'") == 1


@pokrywa_mutacje("odwiaz_dokument_z_encja")
@DWA_TORY
def test_odwiaz_zdejmuje_powiazanie_i_zapisuje_dziennik(klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna):
    """Formularz „Odwiąż” zdejmuje błędne powiązanie i zostawia wpis `dokument_odwiazany` w dzienniku."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/22", data="2026-10-02")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek do odwiązania",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    powiaz = klient.post(
        "/dokumenty/powiaz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "dokument_id": str(dokument),
            "encja_typ": "srodek_trwaly",
            "encja_id": str(srodek),
        },
    )
    assert powiaz.status_code == 200, powiaz.text

    odwiaz = klient.post(
        "/dokumenty/odwiaz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "-odwiaz", "dokument_id": str(dokument)},
    )

    assert odwiaz.status_code == 200, odwiaz.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (None, None)
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany'") == 1


@pokrywa_mutacje("ustaw_date_dokumentu")
def test_ustaw_date_inna_data_tym_samym_tokenem_zapisuje_druga(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Ten sam formularz z tym samym tokenem i inną datą to nowy zapis, a nie wynik pierwszego: data idzie
    do bazy, a dziennik ma dwa wpisy."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/12", data=None)
    przed = _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_data_zmieniona'")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument)}

    pierwszy = klient.post("/dokumenty/ustaw-date", data={**dane, "data_dokumentu": "2026-10-09"})
    drugi = klient.post("/dokumenty/ustaw-date", data={**dane, "data_dokumentu": "2026-10-10"})

    assert pierwszy.status_code == drugi.status_code == 200, drugi.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("2026-10-10",)
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_data_zmieniona'") == przed + 2


@pokrywa_mutacje("ustaw_date_dokumentu")
def test_ustaw_date_ponowny_zapis_po_innej_dacie_zostawia_pierwsza(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje data A.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego, a w bazie zostaje data B."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/14", data=None)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument)}
    for data in ("2026-10-09", "2026-10-10", "2026-10-09"):
        odp = klient.post("/dokumenty/ustaw-date", data={**dane, "data_dokumentu": data})
        assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("2026-10-09",)


@pokrywa_mutacje("ustaw_date_dokumentu")
def test_ustaw_date_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Odmowa (nie ma takiego dokumentu) nic nie zapisuje, więc ten sam token wykonuje poprawione wysłanie."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/13", data=None)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "data_dokumentu": "2026-10-09"}

    klient.post("/dokumenty/ustaw-date", data={**dane, "dokument_id": "999999"})
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == (None,)

    poprawna = klient.post("/dokumenty/ustaw-date", data={**dane, "dokument_id": str(dokument)})
    assert poprawna.status_code == 200, poprawna.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("2026-10-09",)


@pokrywa_mutacje("powiaz_dokument_z_encja")
def test_powiaz_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Encja, której nie ma, to odmowa przed zapisem: poprawiony wybór tym samym tokenem wiąże dokument."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/23", data="2026-10-02")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek testowy",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "dokument_id": str(dokument),
        "encja_typ": "srodek_trwaly",
    }

    klient.post("/dokumenty/powiaz", data={**dane, "encja_id": "999999"})
    assert _wiersz(ustawienia, "SELECT encja_typ FROM dokument WHERE id = ?", (dokument,)) == (None,)

    poprawna = klient.post("/dokumenty/powiaz", data={**dane, "encja_id": str(srodek)})
    assert poprawna.status_code == 200, poprawna.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (
        "srodek_trwaly",
        srodek,
    )


@pokrywa_mutacje("oznacz_dokument_duplikatem")
def test_oznacz_duplikat_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Dokument, którego nie ma, to odmowa przed zapisem: poprawiona para tym samym tokenem zapisuje rozstrzygnięcie."""
    a, b = _para_duplikatow(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_b": str(b)}

    klient.post(
        "/dokumenty/oznacz-duplikat",
        data={**dane, "dokument_a": "999999", "potwierdzenie": f"DUPLIKAT 999999 {b}"},
    )
    assert _liczba(ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu") == 0

    poprawna = klient.post(
        "/dokumenty/oznacz-duplikat",
        data={**dane, "dokument_a": str(a), "potwierdzenie": f"DUPLIKAT {a} {b}"},
    )
    assert poprawna.status_code == 200, poprawna.text
    assert _liczba(ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu") == 1


@pokrywa_mutacje("oznacz_dokumenty_rozne")
def test_oznacz_rozne_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Dokument, którego nie ma, to odmowa przed zapisem: poprawiona para tym samym tokenem zapisuje rozstrzygnięcie."""
    a, b = _para_duplikatow(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_b": str(b)}

    klient.post("/dokumenty/oznacz-rozne", data={**dane, "dokument_a": "999999"})
    assert _liczba(ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu") == 0

    poprawna = klient.post("/dokumenty/oznacz-rozne", data={**dane, "dokument_a": str(a)})
    assert poprawna.status_code == 200, poprawna.text
    assert _liczba(ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu") == 1


def test_powiaz_nieznany_rodzaj_encji_i_zla_liczba_to_400(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    dokument = _dokument(baza_ksiegowa, numer="FZ/21", data="2026-10-02")
    baza = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument)}
    assert klient.post("/dokumenty/powiaz", data={**baza, "encja_typ": "cokolwiek", "encja_id": "1"}).status_code == 400
    assert klient.post("/dokumenty/powiaz", data={**baza, "encja_typ": "srodek_trwaly", "encja_id": "x"}).status_code == 400
    assert _wiersz(ustawienia, "SELECT encja_typ FROM dokument WHERE id = ?", (dokument,)) == (None,)


def _para_duplikatow(baza) -> tuple[int, int]:
    a = _dokument(baza, numer="DUP/5", data="2026-10-07", kwota="100.00")
    b = _dokument(baza, numer="DUP/5", data="2026-10-07", kwota="150.00")
    return a, b


@pokrywa_mutacje("oznacz_dokument_duplikatem")
@DWA_TORY
def test_oznacz_duplikat_zapisuje_rozstrzygniecie_po_pisemnym_potwierdzeniu(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, forma_prawna
):
    a, b = _para_duplikatow(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "dokument_a": str(a),
        "dokument_b": str(b),
        "potwierdzenie": f"DUPLIKAT {a} {b}",
    }
    pierwszy = klient.post("/dokumenty/oznacz-duplikat", data=dane)
    drugi = klient.post("/dokumenty/oznacz-duplikat", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert _wiersz(
        ustawienia,
        "SELECT rozstrzygniecie FROM rozstrzygniecie_duplikatu WHERE dokument_a_id = ? AND dokument_b_id = ?",
        (min(a, b), max(a, b)),
    ) == ("duplikat",)
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE encja = 'rozstrzygniecie_duplikatu'") == 1
    # po rozstrzygnięciu para znika z listy (ten sam adapter co okno)
    assert f"DUPLIKAT {a} {b}" not in klient.get(f"/dokumenty?okres={OKRES}").text


def test_oznacz_duplikat_wymaga_pisemnego_potwierdzenia(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    a, b = _para_duplikatow(baza_ksiegowa)
    odp = klient.post(
        "/dokumenty/oznacz-duplikat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_a": str(a), "dokument_b": str(b), "potwierdzenie": "tak"},
    )
    assert odp.status_code == 400
    assert _liczba(ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu") == 0


@pokrywa_mutacje("powiaz_dokument_z_encja")
def test_lista_encji_z_bazy_i_wybor_zapisuje_powiazanie(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Po wyborze rodzaju fragment listy pokazuje encję z bazy, a formularz z wybranym id zapisuje powiązanie (ta
    sama usługa co okno i CLI). Strona nie wymaga już wpisania numeru encji z pamięci."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/40", data="2026-10-03")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek z listy",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    strona = klient.get(f"/dokumenty?okres={OKRES}")
    assert strona.status_code == 200, strona.text
    assert f'hx-get="/dokumenty/encje?dokument_id={dokument}&amp;encja_typ=srodek_trwaly"' in strona.text

    odp = klient.get(f"/dokumenty/encje?dokument_id={dokument}&encja_typ=srodek_trwaly")
    assert odp.status_code == 200, odp.text
    assert f'<option value="{srodek}">' in odp.text
    assert "Środek z listy" in odp.text

    odp = klient.post(
        "/dokumenty/powiaz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "l",
            "dokument_id": str(dokument),
            "encja_typ": "srodek_trwaly",
            "encja_id": str(srodek),
        },
    )
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (
        "srodek_trwaly",
        srodek,
    )


def test_lista_encji_ucieta_mowi_ile_pozycji_widac(klient, csrf_sesji, baza_ksiegowa):
    """Lista ucięta do 500 pozycji mówi, ile widać i ile jest razem, a nie udaje pełnej listy."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/41", data="2026-10-03")
    for numer in range(501):
        srodki_trwale.przyjmij_srodek_trwaly(
            baza_ksiegowa,
            nazwa=f"Środek {numer}",
            kst="491",
            data_przyjecia=date(2026, 10, 1),
            wartosc_poczatkowa=Decimal("1000"),
            stawka_amortyzacji_roczna=Decimal("0.20"),
        )

    odp = klient.get(f"/dokumenty/encje?dokument_id={dokument}&encja_typ=srodek_trwaly")
    assert odp.status_code == 200, odp.text
    assert odp.text.count("<option ") == 500
    assert "Pokazano 500 z 501 encji tego rodzaju: lista ucięta." in odp.text
    # G-4: przy ucięciu nie ma listy do wyboru (select bez pozycji wyglądałby na pełny), tylko pole z podpowiedziami.
    assert f'<input type="text" id="encja-{dokument}" name="encja_id"' in odp.text
    assert f'list="encje-{dokument}"' in odp.text
    assert "<select" not in odp.text


def test_lista_encji_bez_ucienia_zaczyna_sie_od_wybierz(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """G-4. Lista bez ucięcia zaczyna się od pustej opcji „Wybierz”, a pole jest wymagane: program nie wybiera za
    właściciela pierwszej encji. Wysłanie bez wyboru odmawia (400) i nie zapisuje powiązania."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/43", data="2026-10-03")
    srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek pierwszy",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    odp = klient.get(f"/dokumenty/encje?dokument_id={dokument}&encja_typ=srodek_trwaly")
    assert odp.status_code == 200, odp.text
    assert f'<select id="encja-{dokument}" name="encja_id" required>' in odp.text
    assert '<option value="" selected>Wybierz</option>' in odp.text

    odmowa = klient.post(
        "/dokumenty/powiaz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "e",
            "dokument_id": str(dokument),
            "encja_typ": "srodek_trwaly",
            "encja_id": "",
        },
    )
    assert odmowa.status_code == 400, odmowa.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (None, None)


def test_teka_odnawia_token_a_odwiazanie_nie(klient, csrf_sesji):
    """Teka tylko składa plik z tego, co jest w programie, więc po dopięciu brakującej faktury drugie kliknięcie ma ją
    zbudować od nowa, a nie oddać poprzedni wynik: formularz niesie `data-nowy-token`. Odwiązanie zmienia zapis, więc
    po sukcesie zostaje z tym samym tokenem i powtórka z tymi samymi danymi nie wykona go drugi raz."""
    html = klient.get(f"/dokumenty?okres={OKRES}").text
    for akcja, odnawia in (("/dokumenty/odwiaz", False), (f"/dokumenty/teka?okres={OKRES}", True)):
        formularz = re.search(rf'<form[^>]*action="{re.escape(akcja)}"[^>]*>', html)
        assert formularz is not None, akcja
        assert ("data-nowy-token" in formularz.group(0)) is odnawia, akcja


def test_odwiazanie_tym_samym_tokenem_po_ponownym_powiazaniu_nie_odwiazuje_drugi_raz(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    """Po sukcesie odwiązania formularz zostaje z tym samym tokenem. Gdy dokument został ponownie powiązany, stary
    formularz z tymi samymi danymi nie zdejmuje powiązania drugi raz: to powtórka wyniku pierwszego wysłania."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/44", data="2026-10-03")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek powtórki",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    powiazanie = {"csrf": csrf_sesji, "dokument_id": str(dokument), "encja_typ": "srodek_trwaly", "encja_id": str(srodek)}
    assert klient.post("/dokumenty/powiaz", data={**powiazanie, "token_operacji": TOKEN + "p1"}).status_code == 200

    odwiazanie = {"csrf": csrf_sesji, "token_operacji": TOKEN + "-o", "dokument_id": str(dokument)}
    pierwsze = klient.post("/dokumenty/odwiaz", data=odwiazanie)
    assert pierwsze.status_code == 200, pierwsze.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (None, None)

    assert klient.post("/dokumenty/powiaz", data={**powiazanie, "token_operacji": TOKEN + "p2"}).status_code == 200
    powtorka = klient.post("/dokumenty/odwiaz", data=odwiazanie)
    assert powtorka.status_code == 200, powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (
        "srodek_trwaly",
        srodek,
    )
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany'") == 1


def test_lista_encji_odmawia_rodzaju_spoza_wyboru(klient, csrf_sesji, baza_ksiegowa):
    dokument = _dokument(baza_ksiegowa, numer="FZ/42", data="2026-10-03")
    assert klient.get(f"/dokumenty/encje?dokument_id={dokument}&encja_typ=wplata").status_code == 400


def test_lista_encji_dla_nieistniejacego_dokumentu_to_404_z_komunikatem(klient, csrf_sesji, baza_ksiegowa):
    # Brak dokumentu to odmowa usługi, a nie błąd programu: odpowiedź to 404 z komunikatem, a nie 500.
    odp = klient.get("/dokumenty/encje?dokument_id=999999&encja_typ=srodek_trwaly")
    assert odp.status_code == 404
    assert "Nie ma dokumentu #999999" in odp.json()["detail"]


@pokrywa_mutacje("oznacz_dokumenty_rozne")
def test_oznacz_rozne_zapisuje_rozstrzygniecie(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    a, b = _para_duplikatow(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_a": str(a), "dokument_b": str(b)}
    pierwszy = klient.post("/dokumenty/oznacz-rozne", data=dane)
    drugi = klient.post("/dokumenty/oznacz-rozne", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert _wiersz(
        ustawienia,
        "SELECT rozstrzygniecie FROM rozstrzygniecie_duplikatu WHERE dokument_a_id = ? AND dokument_b_id = ?",
        (min(a, b), max(a, b)),
    ) == ("nie_duplikat",)
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE encja = 'rozstrzygniecie_duplikatu'") == 1


def test_porownanie_pokazuje_te_same_pola_co_adapter(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    a, b = _para_duplikatow(baza_ksiegowa)
    odp = klient.get(f"/dokumenty/porownanie?a={a}&b={b}")
    assert odp.status_code == 200, odp.text
    wynik = polecenia.porownaj_duplikat_dokumentow(
        ustawienia.cfg, baza_ksiegowa, a, b, kontekst=kontekst_testowy("porównanie")
    )
    assert ", ".join(wynik.roznice) in odp.text
    assert ", ".join(wynik.zgodne_pola) in odp.text
    assert klient.get("/dokumenty/porownanie?a=x&b=1").status_code == 400


# --- teka dla księgowej ---------------------------------------------------


def _nazwy_i_spis(odpowiedz) -> tuple[list[str], str]:
    """Lista nazw w ZIP-ie i `spis.csv`. Bajtów ZIP-a nie porównujemy: niosą czasy plików."""
    with zipfile.ZipFile(io.BytesIO(odpowiedz.content)) as teka:
        return sorted(teka.namelist()), teka.read("spis.csv").decode("utf-8")


@pokrywa_mutacje("zbuduj_teke_ksiegowa")
@DWA_TORY
def test_teka_ze_strony_pokazuje_wynik_z_linkiem_i_oddaje_zip_adaptera(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    przed = _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'teka_ksiegowa'")

    pierwszy = klient.post(f"/dokumenty/teka?okres={OKRES}", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    drugi = klient.post(f"/dokumenty/teka?okres={OKRES}", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    # Wynik strony: nagłówek z okresem i link do ZIP-a (braki idą w tym samym wyniku, przed pobraniem).
    assert f"Teka za {OKRES}" in pierwszy.text
    assert f"/dokumenty/teka/pobierz?okres={OKRES}" in pierwszy.text
    # Drugie wysłanie tym samym tokenem to powtórka: jeden wpis w dzienniku, nie dwa.
    assert "nic nie zapisano drugi raz" in drugi.text
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'teka_ksiegowa'") == przed + 1

    na_dysku = ustawienia.cfg.sciezka("eksport") / f"teka-ksiegowa-{OKRES}.zip"
    assert na_dysku.is_file()
    pobrany = klient.get(f"/dokumenty/teka/pobierz?okres={OKRES}")
    assert pobrany.status_code == 200, pobrany.text
    assert pobrany.headers["content-disposition"].startswith("attachment")
    nazwy, _spis = _nazwy_i_spis(pobrany)
    assert "spis.csv" in nazwy


def test_pobranie_teki_bez_wczesniejszego_zbudowania_to_404(klient, csrf_sesji, ustawienia):
    odp = klient.get(f"/dokumenty/teka/pobierz?okres={OKRES}")
    assert odp.status_code == 404
    assert "Zbuduj tekę" in odp.json()["detail"]
    assert not list(ustawienia.cfg.sciezka("eksport").glob("teka-ksiegowa-*.zip"))

@DWA_TORY
def test_formularz_teki_wysyla_htmx_do_miejsca_na_wynik(klient, csrf_sesji, forma_prawna):
    # Bez hx-post przeglądarka dostawała goły fragment z wynikiem zamiast wyniku w tym ekranie. Formularz ma zwykłe
    # method=post (bez JS), hx-post z tym samym adresem i hx-target na miejsce wyniku pod przyciskiem.
    html = klient.get(f"/dokumenty?okres={OKRES}").text
    formularz = re.search(rf'<form[^>]*action="/dokumenty/teka\?okres={OKRES}"[^>]*>', html)

    assert formularz is not None, html
    assert 'method="post"' in formularz.group(0)
    assert f'hx-post="/dokumenty/teka?okres={OKRES}"' in formularz.group(0)
    assert 'hx-target="#wynik-teka"' in formularz.group(0)
    assert 'id="wynik-teka"' in html
    assert ">Zbuduj tekę</button>" in html


def test_teka_zly_okres_to_400_bez_pliku_i_bez_dziennika(klient, csrf_sesji, ustawienia):
    for zly in ("2026-13", "abc", ""):
        odp = klient.post(f"/dokumenty/teka?okres={zly}", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
        assert odp.status_code == 400, (zly, odp.text)
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'teka_ksiegowa'") == 0
    assert not list(ustawienia.cfg.sciezka("eksport").glob("teka-ksiegowa-*.zip"))


def _umowa_dane(csrf: str, token: str, **zmiany) -> dict:
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "rodzaj": "umowa",
        "nazwa": "Ubezpieczenie OC firmy",
        "wygasa": "2027-06-30",
        "bezterminowa": "",
        "kontrahent": "Towarzystwo Testowe",
        "numer": "OC/2026/77",
        "uwagi": "",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("dodaj_umowe", "dodaj_umowe_z_bajtow")
def test_umowa_ze_skanem_zapisuje_wiersz_i_dokument_w_rejestrze(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Umowa z PDF-em ze strony: wiersz `umowa` z numerem i datą, skan w rejestrze dokumentów
    powiązany z tą umową. Ta sama usługa co `umowy dodaj --plik`."""
    skan = b"%PDF-1.4\nsyntetyczny skan umowy OC\n%%EOF\n"
    odp = klient.post(
        "/dokumenty/umowa",
        data=_umowa_dane(csrf_sesji, TOKEN),
        files={"plik": ("oc-2026.pdf", skan, "application/pdf")},
    )
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT rodzaj, nazwa, numer, data_wygasniecia FROM umowa") == (
        "umowa",
        "Ubezpieczenie OC firmy",
        "OC/2026/77",
        "2027-06-30",
    )
    assert _liczba(ustawienia, "SELECT count(*) FROM dokument WHERE encja_typ = 'umowa'") == 1
    # Kopia nosi nazwe, ktora wyslala przegladarka: `<sha16>-oc-2026.pdf`, a nie nazwe pliku tymczasowego.
    assert _wiersz(ustawienia, "SELECT sciezka FROM dokument WHERE encja_typ = 'umowa'")[0].endswith("-oc-2026.pdf")
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_zapisana'") == 1


def test_umowa_bez_nazwy_to_odmowa_bez_zapisu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post("/dokumenty/umowa", data=_umowa_dane(csrf_sesji, TOKEN + "n", nazwa=" "), files={"plik": ("x.pdf", b"%PDF", "application/pdf")})
    assert "Podaj nazwę umowy albo polisy." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM umowa") == 0


@pokrywa_mutacje("zamknij_umowe")
def test_zamkniecie_umowy_po_numerze_zapisuje_dzien(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    klient.post("/dokumenty/umowa", data=_umowa_dane(csrf_sesji, TOKEN + "u"), files={"plik": ("x.pdf", b"%PDF-1", "application/pdf")})
    numer = _wiersz(ustawienia, "SELECT id FROM umowa")[0]
    odp = klient.post(
        "/dokumenty/umowa/zamknij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "umowa_id": str(numer)},
    )
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT zamknieta_dnia FROM umowa WHERE id = ?", (numer,))[0] is not None
    assert _liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_zamknieta'") == 1


@pokrywa_mutacje("dodaj_umowe")
@pytest.mark.parametrize("plik", [None, ("", b"", "application/octet-stream")])
def test_umowa_bez_skanu_zapisuje_wiersz_bez_dokumentu(klient, csrf_sesji, ustawienia, baza_ksiegowa, plik):
    """Skan jest nieobowiązkowy. Puste pole pliku w przeglądarce to część z pustą nazwą, a brak pola to `None`.
    Polisa bez skanu to wiersz `umowa` bez dokumentu, tak jak `umowy dodaj` bez `--plik`."""
    pliki = None if plik is None else {"plik": plik}
    odp = klient.post("/dokumenty/umowa", data=_umowa_dane(csrf_sesji, TOKEN + "b"), files=pliki)
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT rodzaj, nazwa, numer, data_wygasniecia, dokument_id FROM umowa") == (
        "umowa",
        "Ubezpieczenie OC firmy",
        "OC/2026/77",
        "2027-06-30",
        None,
    )
    assert _liczba(ustawienia, "SELECT count(*) FROM dokument WHERE encja_typ = 'umowa'") == 0


@pokrywa_mutacje("powiaz_dokument_z_encja")
def test_powiaz_po_odmowie_poprawiony_formularz_zapisuje_na_tym_samym_tokenie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    """Odmowa usługi zwalnia token: poprawiony formularz wysłany z tym samym tokenem wykonuje się, zamiast
    odtwarzać starą odmowę."""
    dokument = _dokument(baza_ksiegowa, numer="FZ/30", data="2026-10-02")
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        baza_ksiegowa,
        nazwa="Środek testowy 2",
        kst="491",
        data_przyjecia=date(2026, 10, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    zla = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "p",
        "dokument_id": "999999",
        "encja_typ": "srodek_trwaly",
        "encja_id": str(srodek),
    }
    assert klient.post("/dokumenty/powiaz", data=zla).status_code == 400
    odp = klient.post("/dokumenty/powiaz", data=dict(zla, dokument_id=str(dokument)))
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)) == (
        "srodek_trwaly",
        srodek,
    )


@pokrywa_mutacje("ustaw_date_dokumentu")
def test_ustaw_date_po_odmowie_poprawiony_formularz_zapisuje_na_tym_samym_tokenie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    dokument = _dokument(baza_ksiegowa, numer="FZ/31", data=None)
    zla = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "d",
        "dokument_id": "999999",
        "data_dokumentu": "2026-10-09",
    }
    assert klient.post("/dokumenty/ustaw-date", data=zla).status_code == 400
    odp = klient.post("/dokumenty/ustaw-date", data=dict(zla, dokument_id=str(dokument)))
    assert odp.status_code == 200, odp.text
    assert _wiersz(ustawienia, "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("2026-10-09",)


@pokrywa_mutacje("oznacz_dokumenty_rozne")
def test_oznacz_rozne_po_odmowie_poprawiony_formularz_zapisuje_na_tym_samym_tokenie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    a, b = _para_duplikatow(baza_ksiegowa)
    zla = {"csrf": csrf_sesji, "token_operacji": TOKEN + "r", "dokument_a": "999999", "dokument_b": str(b)}
    assert klient.post("/dokumenty/oznacz-rozne", data=zla).status_code == 400
    odp = klient.post("/dokumenty/oznacz-rozne", data=dict(zla, dokument_a=str(a)))
    assert odp.status_code == 200, odp.text
    assert _liczba(
        ustawienia, "SELECT count(*) FROM rozstrzygniecie_duplikatu WHERE rozstrzygniecie = 'nie_duplikat'"
    ) == 1


@pokrywa_mutacje("uzupelnij_numer_dokumentu")
def test_uzupelnij_numer_zapisuje_pusty_numer_przez_te_sama_usluge(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Strona uzupełnia pusty numer tą samą usługą co okno i CLI. Drugie wysłanie z innym numerem nie nadpisuje pierwszego.
    Ręcznie: pusty numer dostaje „FZ/14”, a próba z „FZ/15” zostaje odrzucona, więc numer nadal „FZ/14”.
    Na kodzie sprzed poprawki trasy nie ma, więc odpowiedź nie jest 200 i asercja na numer pada."""
    dokument = _dokument(baza_ksiegowa, numer=None, data="2026-10-08")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "dokument_id": str(dokument)}
    pierwszy = klient.post("/dokumenty/uzupelnij-numer", data={**dane, "numer_dokumentu": "FZ/14"})
    assert pierwszy.status_code == 200, pierwszy.text
    drugi = klient.post(
        "/dokumenty/uzupelnij-numer",
        data={**dane, "token_operacji": TOKEN + "p2", "numer_dokumentu": "FZ/15"},
    )
    # Dokument ma już numer, więc usługa odmawia (400 z treścią odmowy), a wpisany numer zostaje.
    assert drugi.status_code == 400, drugi.text
    assert "ma już numer" in drugi.text
    assert _wiersz(ustawienia, "SELECT numer_dokumentu FROM dokument WHERE id = ?", (dokument,)) == ("FZ/14",)
