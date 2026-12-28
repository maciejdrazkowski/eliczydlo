"""Ekran „Import historii" na stronie: GET rejestru, POST podglądu (odczyt,
bez zapisu), POST zatwierdzenia (mutacja: wiersze, kopie plików, dziennik),
pisemne potwierdzenie, token jednorazowy i odmowy parsera jako treść strony.

Pliki FA(3) buduje `faktura_xml` z `test_import_historii_fa3` — walidowane
schemą dokumenty, nie maski. Zatwierdzenie z ekranu strony idzie przez ten
sam adapter co okno (`polecenia.zatwierdz_import_faktur`).
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

import xmlschema

from eliczydlo.core import xsd as xsd_modul
from eliczydlo.uslugi.import_historii import FRAZA_POTWIERDZENIA, zatwierdz_faktury_fa3
from tests.conftest import kontekst_testowy
from tests.test_import_historii_fa3 import _przetworzony, faktura_xml, faktura_z_ratami_xml
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika

TOKEN = "token-importu-0123456789abcdef"


def _wiersze(baza_ksiegowa, sql: str, parametry: tuple[object, ...] = ()) -> list[tuple]:
    return list(baza_ksiegowa.execute(sql, parametry).fetchall())


def _liczba(baza_ksiegowa, sql: str) -> int:
    return int(baza_ksiegowa.execute(sql).fetchone()[0])


def _wgraj(klient, csrf: str, nazwy_i_bajty: list[tuple[str, bytes]], **pola: str):
    return klient.post(
        "/import-historii/podglad",
        data={"csrf": csrf, **pola},
        files=[("pliki", (nazwa, bajty, "application/xml")) for nazwa, bajty in nazwy_i_bajty],
    )


def _zatwierdz(
    klient,
    csrf: str,
    nazwy_i_bajty: list[tuple[str, bytes]],
    token: str = TOKEN,
    skroty: list[str] | None = None,
):
    """Formularz zatwierdzenia: skróty SHA-256 z podglądu tych samych plików (domyślnie podgląd
    właśnie je pokazał). `skroty` podmienia je, żeby zasymulować inną partię."""
    if skroty is None:
        skroty = [hashlib.sha256(bajty).hexdigest() for _, bajty in nazwy_i_bajty]
    return klient.post(
        "/import-historii/zatwierdz",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "potwierdzenie": FRAZA_POTWIERDZENIA,
            "sha256": skroty,
        },
        files=[("pliki", (nazwa, bajty, "application/xml")) for nazwa, bajty in nazwy_i_bajty],
    )


def test_strona_pokazuje_rejestr_formularze_i_wiersz_podmiotu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zatwierdz_faktury_fa3(
        ustawienia.cfg,
        baza_ksiegowa,
        [("a.xml", faktura_xml("FV/2024/12"))],
        kontekst=kontekst_testowy(),
    )

    odp = klient.get("/import-historii")
    assert odp.status_code == 200
    assert "Podgląd partii plików FA(3)" in odp.text
    assert "Rejestr importu — wszystkie lata" in odp.text
    assert "FV/2024/12" in odp.text
    assert re.search(r'action="/import-historii/podglad(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/import-historii/zatwierdz(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert f"wpisz: <code>{FRAZA_POTWIERDZENIA}</code>" in odp.text


def test_strona_zakladki_roku_wskazuja_wiersz_i_wszystkie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Dwie faktury z różnych lat: zakładka zawęża rejestr, a nie tylko podświetla siebie.
    zatwierdz_faktury_fa3(
        ustawienia.cfg,
        baza_ksiegowa,
        [
            ("a.xml", faktura_xml("FV/2024/12", data_wystawienia=date(2024, 12, 20))),
            ("b.xml", faktura_xml("FV/2025/1", data_wystawienia=date(2025, 3, 14))),
        ],
        kontekst=kontekst_testowy(),
    )

    wszystko = klient.get("/import-historii")
    assert 'aria-current="page" class="aktywna">wszystkie</a>' in wszystko.text
    assert "FV/2024/12" in wszystko.text and "FV/2025/1" in wszystko.text
    zawezony = klient.get("/import-historii", params={"rok": "2024"})
    assert zawezony.status_code == 200
    assert 'aria-current="page" class="aktywna">2024</a>' in zawezony.text
    assert 'aria-current="page" class="aktywna">wszystkie</a>' not in zawezony.text
    assert "FV/2024/12" in zawezony.text
    assert "FV/2025/1" not in zawezony.text
    zawezony_2025 = klient.get("/import-historii", params={"rok": "2025"})
    assert zawezony_2025.status_code == 200
    assert "FV/2025/1" in zawezony_2025.text
    assert "FV/2024/12" not in zawezony_2025.text
    zly_rok = klient.get("/import-historii", params={"rok": "20x5"})
    assert zly_rok.status_code == 400


def test_podglad_pokazuje_wiersze_i_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _wgraj(
        klient,
        csrf_sesji,
        [("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2"))],
    )

    assert odp.status_code == 200, odp.text
    assert "Wynik podglądu: 2 nowych, 0 duplikatów, 0 odmów" in odp.text
    assert "FV/2025/1" in odp.text and "FV/2025/2" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0
    assert liczba_dziennika(ustawienia, "import_historii_faktury") == 0


def test_podglad_odmowa_nieczytelnego_pliku_jest_w_tabeli(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zepsuty = _przetworzony(faktura_xml(), "f:Fa/f:RodzajFaktury", "KOR")

    odp = _wgraj(klient, csrf_sesji, [("zly.xml", zepsuty), ("dobry.xml", faktura_xml("FV/2025/1"))])

    assert odp.status_code == 200, odp.text
    assert "1 nowych, 0 duplikatów, 1 odmów" in odp.text
    assert "ODMOWA" in odp.text
    assert "Zatwierdzenie odmówi całą partię" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0


def test_podglad_bez_odmow_nie_pokazuje_ostrzezenia_o_odmowie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Czysta partia: 0 odmów, więc ostrzeżenie o odmowie zatwierdzenia nie może się pojawić.
    odp = _wgraj(klient, csrf_sesji, [("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2"))])

    assert odp.status_code == 200, odp.text
    assert "Wynik podglądu: 2 nowych, 0 duplikatów, 0 odmów" in odp.text
    assert "odmówi całą partię" not in odp.text


def test_podglad_trzech_plikow_kompiluje_schemat_raz(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Partia trzech plików FA(3), jeden błędny: schemat kompilowany raz, a odmowa i wynik jak przy osobnym sprawdzeniu."""
    xsd_modul._schema.cache_clear()
    budowy: list[object] = []
    prawdziwy = xmlschema.XMLSchema

    def liczony(*args, **kwargs):
        budowy.append(args[0])
        return prawdziwy(*args, **kwargs)

    monkeypatch.setattr(xmlschema, "XMLSchema", liczony)
    zepsuty = _przetworzony(faktura_xml(), "f:Fa/f:RodzajFaktury", "KOR")

    odp = _wgraj(
        klient,
        csrf_sesji,
        [("a.xml", faktura_xml("FV/2025/1")), ("zly.xml", zepsuty), ("b.xml", faktura_xml("FV/2025/2"))],
    )

    assert odp.status_code == 200, odp.text
    assert "2 nowych, 0 duplikatów, 1 odmów" in odp.text
    assert "ODMOWA" in odp.text
    assert "ta wersja importu czyta wyłącznie faktury podstawowe (VAT), bez korekt i zaliczek." in odp.text
    assert len(budowy) == 1
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0


def test_podglad_dwoch_plikow_o_tej_samej_nazwie_to_400(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    ten_sam = faktura_xml("FV/2025/1")
    odp = _wgraj(klient, csrf_sesji, [("a.xml", ten_sam), ("a.xml", ten_sam)])
    assert odp.status_code == 400
    assert "tej samej nazwie" in odp.text


def test_podglad_bez_csrf_to_403(klient, csrf_sesji):
    odp = klient.post(
        "/import-historii/podglad",
        files=[("pliki", ("a.xml", faktura_xml(), "application/xml"))],
    )
    assert odp.status_code == 403


@pokrywa_mutacje("zatwierdz_import_faktur")
def test_zatwierdzenie_zapisuje_rejestr_dziennik_i_kopie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _zatwierdz(
        klient,
        csrf_sesji,
        [("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2"))],
    )

    assert odp.status_code == 200, odp.text
    assert "Zaimportowano faktur: 2" in odp.text
    wiersze = _wiersze(baza_ksiegowa, "SELECT numer, rok, sciezka_xml FROM faktura_import ORDER BY numer")
    assert [w[0] for w in wiersze] == ["FV/2025/1", "FV/2025/2"]
    assert [w[1] for w in wiersze] == [2025, 2025]
    for _, _, sciezka in wiersze:
        assert Path(sciezka).is_file(), sciezka
    assert liczba_dziennika(ustawienia, "import_historii_faktury") == 2


def test_zatwierdzenie_wymaga_pisemnego_potwierdzenia(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/import-historii/zatwierdz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "potwierdzenie": "import"},
        files=[("pliki", ("a.xml", faktura_xml(), "application/xml"))],
    )
    assert odp.status_code == 400
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0


def test_zatwierdzenie_drugi_raz_z_tym_samym_tokenem_nie_dopisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    pierwszy = _zatwierdz(klient, csrf_sesji, [("a.xml", faktura_xml("FV/2025/1"))])
    drugi = _zatwierdz(klient, csrf_sesji, [("a.xml", faktura_xml("FV/2025/1"))])

    assert pierwszy.status_code == drugi.status_code == 200
    assert "Zaimportowano faktur: 1" in pierwszy.text
    assert "nie zostało wykonane drugi raz" in drugi.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 1
    assert liczba_dziennika(ustawienia, "import_historii_faktury") == 1


def test_ten_sam_token_z_innym_plikiem_importuje_druga_partie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z trescia plikow: inny plik pod tym samym tokenem to nowy import, a nie powtórka.
    pierwszy = _zatwierdz(klient, csrf_sesji, [("a.xml", faktura_xml("FV/2025/1"))])
    drugi = _zatwierdz(klient, csrf_sesji, [("b.xml", faktura_xml("FV/2025/2"))])

    assert pierwszy.status_code == drugi.status_code == 200
    assert "Zaimportowano faktur: 1" in drugi.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 2


def test_zatwierdzenie_duplikatu_jest_pomijany_z_komunikatem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    plik = faktura_xml("FV/2025/1")
    zatwierdz_faktury_fa3(
        ustawienia.cfg, baza_ksiegowa, [("a.xml", plik)], kontekst=kontekst_testowy()
    )

    odp = _zatwierdz(klient, csrf_sesji, [("a.xml", plik)], token=TOKEN + "x")

    assert odp.status_code == 200, odp.text
    assert "Zaimportowano faktur: 0" in odp.text
    assert "Pominięte duplikaty: FV/2025/1" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 1


def test_zatwierdzenie_konfliktu_numeru_zwraca_odmowe_strony(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zatwierdz_faktury_fa3(
        ustawienia.cfg,
        baza_ksiegowa,
        [("a.xml", faktura_xml("FV/2025/1", nabywca_nip="1111111111"))],
        kontekst=kontekst_testowy(),
    )

    odp = _zatwierdz(
        klient,
        csrf_sesji,
        [("b.xml", faktura_xml("FV/2025/1", nabywca_nip="2222222222"))],
        token=TOKEN + "k",
    )

    assert odp.status_code == 200, odp.text
    assert "numer już w rejestrze dla innego nabywcy" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 1


def test_zatwierdzenie_innej_partii_niz_w_podgladzie_odmawia(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Podgląd pokazał plik A; formularz zatwierdzenia z plikiem B i skrótem A to odmowa, nie zapis."""
    podgladany = faktura_xml("FV/2025/1")
    odp_podgladu = _wgraj(klient, csrf_sesji, [("a.xml", podgladany)])
    assert odp_podgladu.status_code == 200, odp_podgladu.text

    odp = _zatwierdz(
        klient,
        csrf_sesji,
        [("b.xml", faktura_xml("FV/2025/2"))],
        token=TOKEN + "b",
        skroty=[hashlib.sha256(podgladany).hexdigest()],
    )

    assert odp.status_code == 200, odp.text
    assert "nie są tymi, które pokazał podgląd" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0

    # Odmowa pada przed zapisem, więc token został zwolniony: zatwierdzenie tych samych plików z podglądu
    # tym samym tokenem ma zaimportować fakturę raz.
    poprawione = _zatwierdz(klient, csrf_sesji, [("a.xml", podgladany)], token=TOKEN + "b")

    assert poprawione.status_code == 200, poprawione.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 1


def test_zatwierdzenie_bez_podgladu_odmawia(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _zatwierdz(klient, csrf_sesji, [("a.xml", faktura_xml("FV/2025/1"))], skroty=[])

    assert odp.status_code == 200, odp.text
    assert "nie są tymi, które pokazał podgląd" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM faktura_import") == 0


def test_podglad_raty_pokazuje_uwage_a_zatwierdzenie_zapisuje_bez_terminu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Faktura na raty wchodzi w całości: strona pokazuje ją jako nową z uwagą o ratach, a zatwierdzenie zapisuje
    ją z pustym terminem płatności, bez odmowy partii."""
    plik = faktura_z_ratami_xml("FV/2025/9")

    odp = _wgraj(klient, csrf_sesji, [("raty.xml", plik)])

    assert odp.status_code == 200, odp.text
    assert "Wynik podglądu: 1 nowych, 0 duplikatów, 0 odmów" in odp.text
    assert "raty: w pliku" in odp.text

    odp = _zatwierdz(klient, csrf_sesji, [("raty.xml", plik)])

    assert odp.status_code == 200, odp.text
    assert _wiersze(baza_ksiegowa, "SELECT numer, termin_platnosci FROM faktura_import") == [("FV/2025/9", None)]
