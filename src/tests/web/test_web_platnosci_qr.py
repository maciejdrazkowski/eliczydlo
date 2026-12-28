"""Kod QR przelewu (standard ZBP 2D) na stronie „Płatności” (krok 6).

Przycisk w wierszu POST-uje `/platnosci/qr-przelew`, trasa woła TEN SAM
adapter co okno (`klienci.polecenia.zapisz_kod_qr_przelewu`), a CLI
(`podatki qr-przelew`) funkcję `uslugi.przelew_qr.generuj` wprost, więc
bajty odpowiedzi to bajty pliku z CLI, a skutek w bazie to wpis
`qr_przelew_zapisany` w
dzienniku zdarzeń. Odmowa domeny (kwota wyrównana, brak rachunku
składkowego ZUS) to 409 z treścią odmowy i bez pliku.
"""

from __future__ import annotations

import re

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.conftest import oznacz_profil_vat
from tests.web.pomocnicze_miesiaca import (
    OKRES,
    TOKEN,
    kontekst,
    liczba_dziennika,
    tekst_strony,
    uruchom_cli,
)


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    from tests.conftest import zasiej_zbieg_tytulow

    zasiej_zbieg_tytulow(baza_ksiegowa)


def _zasiej_profil_miesieczny(conn) -> None:
    """Profil czynny MIESIĘCZNY od początku działalności: kwota VAT za miesiąc liczy się
    tylko przy znanej metodzie (tri-stan `jpk_kwartalny`), więc zasiew podaje ją wprost."""
    from datetime import date

    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _zasiej_nadwyzke_okresu(conn, cfg) -> None:
    """Firma czynna od lipca 2026 bez deklaracji w programie: P_39 za OKRES wpisuje człowiek, także zero
    (`jpk nadwyzka-otwarcia`). Bez tego wpisu VAT za OKRES nie ma kwoty i płatności za ten okres odmawiają."""
    from eliczydlo.uslugi import jpk as uslugi_jpk

    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst())


def _zasiej_vat(conn, cfg, *, z_profilem: bool = True) -> None:
    """Faktura sprzedaży 1000 netto / 230 VAT w okresie testowym — ten sam
    zasiew co `tests/test_przelew_qr.py` (P_51 do zapłaty = 230,00 zł)."""
    from eliczydlo.rejestr_vat import model as rv
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    if z_profilem:
        _zasiej_profil_miesieczny(conn)
        _zasiej_nadwyzke_okresu(conn, cfg)
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9")
    rv.zasilanie_sprzedaz(conn, faktura_id)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _plik(cfg, rodzaj="vat"):
    return cfg.sciezka("biezace") / "2026" / "przelewy" / f"{OKRES}-qr-przelew-{rodzaj}.png"


@pokrywa_mutacje("zapisz_kod_qr_przelewu")
def test_kod_qr_jest_bajt_w_bajt_taki_jak_z_cli_i_zostawia_wpis_dziennika(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _zasiej_vat(baza_ksiegowa, ustawienia.cfg)
    przed = liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany")

    odp = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="vat")

    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert _plik(ustawienia.cfg).name in odp.headers["content-disposition"]
    assert odp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert odp.content == _plik(ustawienia.cfg).read_bytes()
    # Skutek w bazie: wpis w dzienniku zdarzeń (plik na dysku jest dowodem,
    # wpis mówi, kiedy i po co go zapisano).
    assert liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany") == przed + 1

    # CLI pisze TEN SAM plik tym samym adapterem: bajt w bajt. Plik strony usuwamy przed CLI, bo inaczej
    # porównanie czytałoby ten sam plik i przechodziłoby, nawet gdyby CLI niczego nie zapisał.
    bajty_strony = odp.content
    _plik(ustawienia.cfg).unlink()
    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", "vat"
    )
    assert kod == 0, wyjscie
    assert _plik(ustawienia.cfg).is_file()
    assert _plik(ustawienia.cfg).read_bytes() == bajty_strony


def test_przycisk_jest_w_wierszach_tabeli(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    from tests.web.pomocnicze_miesiaca import zasiej_przychod

    # Profil czynny MIESIĘCZNY i faktura z VAT 230,00 zł: bez profilu nie ma wiersza VAT,
    # a bez kwoty do zapłaty wiersz niesie powód zamiast przycisku.
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    _zasiej_vat(baza_ksiegowa, ustawienia.cfg)
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "/platnosci/qr-przelew" in odp.text
    assert "Kod QR (PNG)" in tekst
    # Wiersz z kodem niesie formularz: okres i rodzaj wracają w polach ukrytych; wiersz bez kodu go nie ma (test niżej).
    assert 'name="rodzaj" value="vat"' in odp.text


def test_wiersz_bez_kodu_ma_powod_a_nie_formularz(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Składka zdrowotna bez rachunku składkowego w configu nie ma kodu: strona pokazuje ten sam powód, który
    odmawia zapisem, zamiast formularza z przyciskiem. VAT z kwotą formularz ma."""
    from tests.web.pomocnicze_miesiaca import zasiej_przychod

    # Profil od 1 stycznia: składka liczy się z dochodu narastająco, a bez profilu od początku roku
    # nie ma kwoty i powodem byłaby kwota, a nie brak rachunku.
    oznacz_profil_vat(baza_ksiegowa)
    _zasiej_nadwyzke_okresu(baza_ksiegowa, ustawienia.cfg)
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    _zasiej_vat(baza_ksiegowa, ustawienia.cfg, z_profilem=False)
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "rachunek_skladkowy" in tekst and "PUE/eZUS" in tekst
    assert 'name="rodzaj" value="skladka_zdrowotna"' not in odp.text
    assert 'name="rodzaj" value="vat"' in odp.text


def test_odmowa_bez_rachunku_zus_to_409_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    from tests.web.pomocnicze_miesiaca import zasiej_przychod

    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    oznacz_profil_vat(baza_ksiegowa)
    odp = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="skladka_zdrowotna")
    assert odp.status_code == 409
    assert "rachunek_skladkowy" in odp.text and "PUE/eZUS" in odp.text
    assert not _plik(ustawienia.cfg, "skladka_zdrowotna").exists()


def test_odmowa_wyrownanego_zobowiazania_i_zlego_rodzaju(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """VAT za wrzesień przy profilu czynnym: faktura 1000,00 + 230,00 VAT daje należność 230,00 zł, a wpłata 230,00 zł
    ją wyrównuje. Kod nie powstaje (409 z „jest wyrównane”), pliku nie ma. Odmowa nie jest „VAT nie dotyczy”."""
    from datetime import date
    from decimal import Decimal

    from eliczydlo.podatki import wplaty

    _zasiej_vat(baza_ksiegowa, ustawienia.cfg)
    wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 9, 25),
        okres=OKRES,
        kwota=Decimal("230.00"),
    )
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="vat")
    assert odp.status_code == 409
    assert "jest wyrównane" in odp.text
    assert "nie powstanie" in odp.text
    assert "VAT nie dotyczy" not in odp.text
    assert not _plik(ustawienia.cfg).exists()

    zly = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="nie-ma-takiego")
    assert zly.status_code == 409
    assert "nieznany" in zly.text


def _ustaw_status_vat(ustawienia, wartosc: str) -> None:
    """Zapisuje `[dzialalnosc] status_vat` do `config.toml` i w pamięci dla usług w teście. Główna firma czyta
    ten plik przy każdym żądaniu (`cfg_podmiotu`), więc sama zmiana `dane_surowe` do trasy nie dociera."""
    ustawienia.cfg.dane_surowe.setdefault("dzialalnosc", {})["status_vat"] = wartosc
    sciezka = ustawienia.cfg.plik_config
    tekst, n = re.subn(
        r'(?m)^status_vat = "[^"]*"', f'status_vat = "{wartosc}"', sciezka.read_text(encoding="utf-8"), count=1
    )
    assert n == 1, "w [dzialalnosc] nie ma status_vat"
    sciezka.write_text(tekst, encoding="utf-8")


def test_bez_profilu_kod_qr_vat_to_409_i_zaden_plik(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Bez profilu metoda VAT jest nieznana (tri-stan): kwoty nie ma, więc odmowa (409) ma nazwać profil,
    a pliku PNG nie może być. Config piaskownicy mówi „niezarejestrowany”, a wtedy program odmawia wcześniej,
    z innym powodem („VAT nie dotyczy”). Dlatego status ustawiamy na „czynny” w `config.toml`, który aplikacja czyta
    przy każdym żądaniu."""
    _ustaw_status_vat(ustawienia, "czynny")
    _zasiej_vat(baza_ksiegowa, ustawienia.cfg, z_profilem=False)

    odp = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="vat")

    assert odp.status_code == 409
    assert "nie da się policzyć" in odp.text
    assert "Brak profilu podatkowego" in odp.text
    assert "VAT nie dotyczy" not in odp.text
    assert not _plik(ustawienia.cfg).exists()


def test_zle_wejscie_i_tylko_post(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres="").status_code == 400
    assert _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres="x").status_code == 400
    assert _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="").status_code == 400
    assert _post(
        klient, csrf_sesji, "/platnosci/qr-przelew", token="krotki", okres=OKRES, rodzaj="vat"
    ).status_code == 400
    assert klient.get("/platnosci/qr-przelew").status_code == 405


def test_kod_qr_zaliczki_pit_niesie_tytul_z_symbolu_formy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Kod QR zaliczki PIT z przycisku strony niesie tytuł z symbolem formy (przy podatku
    liniowym `PPL`). Tytuł zapisuje się w dzienniku z kodem (`dane_po`), więc czytamy go stamtąd."""
    import json

    from datetime import date

    from eliczydlo.podatki import profil as podatki_profil
    from tests.web.pomocnicze_miesiaca import zasiej_przychod

    # Zaliczka PIT liczy się narastająco od 1 stycznia, więc profil musi obejmować cały rok.
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    baza_ksiegowa.commit()
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    _zasiej_nadwyzke_okresu(baza_ksiegowa, ustawienia.cfg)

    odp = _post(klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="zaliczka_pit")
    assert odp.status_code == 200 and odp.content.startswith(b"\x89PNG\r\n\x1a\n")
    (dane_po,) = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'qr_przelew_zapisany' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert json.loads(dane_po)["tytul"] == f"PPL {OKRES[2:4]}M{OKRES[5:7]} / NIP {ustawienia.cfg.firma_nip}"


def test_bez_csrf_odmowa(klient, csrf_sesji):
    odp = klient.post(
        "/platnosci/qr-przelew",
        data={"token_operacji": TOKEN, "okres": OKRES, "rodzaj": "vat"},
    )
    assert odp.status_code in (400, 403)


def test_odmowa_domeny_nie_dotyka_odczytu_kroku_6(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Po odmowie kodu QR (składka bez NRS) odczyt kroku 6 na stronie
    pozostaje — strona nie chowa tabeli zobowiązań, odmowa dotyczy jednej
    pozycji, nie widoku (odpowiednik `_blad_kodu_qr` w oknie)."""
    from tests.web.pomocnicze_miesiaca import zasiej_przychod

    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    assert _post(
        klient, csrf_sesji, "/platnosci/qr-przelew", okres=OKRES, rodzaj="skladka_zdrowotna"
    ).status_code == 409
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "Składka zdrowotna" in tekst
    # i kod dla VAT z zasianego przychodu nadal powstaje po odmowie składki
    _zasiej_vat(baza_ksiegowa, ustawienia.cfg)
    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", "vat"
    )
    assert kod == 0, wyjscie
    assert "Zapisano" in wyjscie
