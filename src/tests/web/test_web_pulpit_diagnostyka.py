"""Ekrany `pulpit` (pełny) i `centrum_diagnostyka`:
widok równa się wynikowi `polecenia.pobierz_dane_pulpitu` /
`pobierz_diagnostyke`, oba tory księgowe. Operacje szkieletu 1c (integralność
bazy, biała lista) mają własne testy w `test_web_operacje.py`."""

from __future__ import annotations

import re

import ast
import dataclasses
import os
import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core.plik_wyniku import PlikWynikuError, zapisz_wpis_z_plikiem
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.web import ekrany, ekrany_gui
from eliczydlo.web.formaty import kwota
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.pulpit import NAPIS_LUK_NIE_LICZONYCH
from eliczydlo.uslugi.zaleglosci import Nieustalone, Zaleglosc, Zaleglosci
from eliczydlo.web.trasy import centrum_diagnostyka, pulpit
from tests.conftest import kontekst_testowy
from tests.test_architektura import PACKAGE_ROOT, _parsuj
from tests.web import dane_testowe
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele, tekst_widoczny
from tests.web.pomocnicze_ekranow import TOKEN

TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])


def _cel_otwarty_do_zapisu(*_argumenty, **_slowa):
    raise PermissionError("plik otwarty w innym programie")


def _zwin(napis: str) -> str:
    return " ".join(napis.split())


# --- pulpit -------------------------------------------------------------------


@TORY
def test_pulpit_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    if forma_prawna == "jdg":
        dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    # Strona liczy z zegara strony (`kon.teraz`), więc adapter dostaje TEN
    # SAM dzień; bez `dzisiaj` liczył z zegara komputera i lista terminów
    # (okno 30 dni od „dziś”) rozjeżdżała się ze stroną.
    dane = polecenia.pobierz_dane_pulpitu(
        ustawienia.cfg,
        baza_ksiegowa,
        2026,
        kontekst=kontekst_testowy(),
        dzisiaj=ustawienia.zegar().date(),
    )

    odp = klient.get("/?rok=2026")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert f"Pulpit — rok {dane.rok}" in tekst
    assert dane.zaleglosci is not None
    for zaleglosc in dane.zaleglosci.pozycje:
        assert _zwin(zaleglosc.zdanie) in tekst
    for zdanie in dane.zaleglosci_nie_ustalono:
        assert _zwin(zdanie) in tekst
    for termin in dane.terminy:
        assert f"{termin.data.isoformat()} — {_zwin(termin.opis)}" in tekst
    for miesiac in dane.miesiace_bez_wpisow:
        assert miesiac in tekst
    for blokada in dane.blokady:
        assert _zwin(blokada) in tekst
    if dane.automat_pobierania:
        assert _zwin(f"⚠ {dane.automat_pobierania}") in tekst
    assert f"{dane.do_sprawdzenia} do sprawdzenia" in tekst
    if forma_prawna == "jdg":
        assert "Miesiące bez wpisów" in tekst and "Miesiące bez dekretów" not in tekst
        assert "Remanent początkowy: TAK" in tekst
        # wyglądu: lista miesięcy „RRRR-MM: status — przychód …, koszty …”
        # stała się tabelą (miesiąc, plakietka statusu, przychód ze słupkiem,
        # koszty); porównanie przeniesione z napisu na wiersze tabeli.
        tabela = next(t for t in tabele(odp.text) if t and t[0] == ["Miesiąc", "Status", "Przychód", "Koszty"])
        assert tabela[1:] == [
            [m.miesiac, "ZAMKNIĘTY" if m.zamkniety else "otwarty", kwota(m.przychod), kwota(m.koszty)]
            for m in dane.stan.miesiace
        ]
        ostatni = dane.stan.miesiace[-1]
        assert f"Przychód, miesiąc {ostatni.miesiac} {kwota(ostatni.przychod)}" in tekst
        assert f"Miesiące z wpisami {len(dane.stan.miesiace)} z {len(dane.stan.miesiace) + len(dane.miesiace_bez_wpisow)}" in tekst
    else:
        assert dane.stan.miesiace == ()
        assert "Miesiące bez dekretów" in tekst and "Miesiące bez wpisów" not in tekst
        assert "Stan księgi" not in tekst and "Remanent początkowy" not in tekst


def test_pulpit_pokazuje_zaleglosci_i_okresy_nieustalone(
    klient, csrf_sesji, ustawienia, monkeypatch
):
    """Zaległość i okres, którego program nie umiał rozstrzygnąć
    (`Zaleglosci.nie_sprawdzono`), są widoczne na stronie — milczenie
    wyglądałoby jak „nic nie zalega”."""
    oryginal = polecenia.dane_pulpitu
    zaleglosc = Zaleglosc(
        obowiazek="ZUS DRA",
        czego_brak="złożenie",
        okres="2026-08",
        termin=date(2026, 9, 21),
        termin_ustawowy=date(2026, 9, 20),
        dni_po_terminie=10,
        brakuje=None,
        zdanie="ZUS DRA za 2026-08: brak złożenia w bazie.",
        naprawa="zlozenia dodaj",
    )

    def podstawiony(cfg, conn, rok, *, dzisiaj=None):
        return dataclasses.replace(
            oryginal(cfg, conn, rok, dzisiaj=dzisiaj),
            zaleglosci=Zaleglosci(
                na_dzien=date(2026, 10, 1),
                pozycje=(zaleglosc,),
                nie_sprawdzono=(
                    Nieustalone(
                        "2026-07", "JPK_V7M", "JPK_V7M: brak profilu podatkowego"
                    ),
                ),
            ),
        )

    monkeypatch.setattr(polecenia, "dane_pulpitu", podstawiony)

    tekst = tekst_widoczny(klient.get("/?rok=2026").text)

    assert "2026-09-21 — ZUS DRA za 2026-08: brak złożenia w bazie." in tekst
    assert "Po terminie od 10 dni" in tekst
    assert "Nie ustalono za 2026-07: JPK_V7M: brak profilu podatkowego" in tekst


def test_pulpit_ryczaltu_nazywa_luki_ewidencja(klient, csrf_sesji, ustawienia, monkeypatch):
    """Ryczałtowiec widzi na stronie luki z ewidencji przychodów pod nagłówkiem jak w CLI i w oknie.
    Przed poprawką strona pisała „Miesiące bez wpisów” dla każdej firmy KPiR-owej, bez względu na ryczałt."""
    oryginal = polecenia.dane_pulpitu

    def podstawiony(cfg, conn, rok, *, dzisiaj=None):
        return dataclasses.replace(
            oryginal(cfg, conn, rok, dzisiaj=dzisiaj),
            ryczalt=True,
            miesiace_bez_wpisow=("2027-02",),
            miesiace_liczone=True,
            powod_nieliczenia="",
        )

    monkeypatch.setattr(polecenia, "dane_pulpitu", podstawiony)

    tekst = tekst_widoczny(klient.get("/?rok=2026").text)

    assert "Miesiące bez przychodu w ewidencji" in tekst
    assert "Miesiące bez wpisów" not in tekst
    assert "2027-02" in tekst


@pytest.mark.parametrize(
    ("miesiace_bez", "wszystkie", "napis_bez"),
    [
        (("2027-02",), 3, "1 mies. bez przychodu w ewidencji."),
        ((), 3, "Każdy miesiąc do dziś ma przychód w ewidencji."),
    ],
)
def test_kafelek_miesiecy_ryczaltu_liczy_z_ewidencji_na_stronie(
    klient, csrf_sesji, ustawienia, monkeypatch, miesiace_bez, wszystkie, napis_bez
):
    """Strona dla ryczałtowca: „Miesiące z wpisami” liczy z ewidencji przychodów. Styczeń i marzec z przychodem
    przy 15.03.2027 dają „2 z 3” i „1 mies. bez przychodu w ewidencji.”; trzy miesiące z przychodem dają zdanie o komplecie.
    Przed poprawką strona liczyła z KPiR, więc pisała „0 z 0” albo „0 z 1”."""
    oryginal = polecenia.dane_pulpitu

    def podstawiony(cfg, conn, rok, *, dzisiaj=None):
        return dataclasses.replace(
            oryginal(cfg, conn, rok, dzisiaj=dzisiaj),
            ryczalt=True,
            miesiace_bez_wpisow=miesiace_bez,
            miesiace_liczone=True,
            powod_nieliczenia="",
            miesiace_w_zakresie=wszystkie,
            miesiace_z_dekretami=wszystkie - len(miesiace_bez),
        )

    monkeypatch.setattr(polecenia, "dane_pulpitu", podstawiony)

    tekst = tekst_widoczny(klient.get("/?rok=2027").text)

    assert f"{wszystkie - len(miesiace_bez)} z {wszystkie}" in tekst
    assert napis_bez in tekst


def test_pulpit_pokazuje_odsetki_i_odmowe_odsetek(klient, csrf_sesji, ustawienia, monkeypatch):
    """Strona pokazuje zdanie z `Zaleglosc.zdanie`: kwota odsetek i zdanie odmowy
    z usługi trafiają na ekran bez przeliczania po stronie strony."""
    oryginal = polecenia.dane_pulpitu

    def zaleglosc(brakuje: str, termin: date) -> Zaleglosc:
        return Zaleglosc(
            obowiazek="Zaliczka PIT-36L",
            czego_brak="wpłata",
            okres="2026-10",
            termin=termin,
            termin_ustawowy=termin,
            dni_po_terminie=0,
            brakuje=Decimal(brakuje),
            zdanie="Zaliczka PIT-36L za 2026-10: w ewidencji wpłat brakuje.",
            naprawa="",
        )

    pozycje = (
        uslugi_zaleglosci._z_odsetkami(zaleglosc("10000", date(2026, 11, 20)), date(2026, 12, 21)),
        # Termin przed 8.05.2025: brak okna stawki w rejestrze, więc odsetki to odmowa.
        uslugi_zaleglosci._z_odsetkami(zaleglosc("500", date(2025, 5, 6)), date(2026, 3, 20)),
    )

    def podstawiony(cfg, conn, rok, *, dzisiaj=None):
        return dataclasses.replace(
            oryginal(cfg, conn, rok, dzisiaj=dzisiaj),
            zaleglosci=Zaleglosci(na_dzien=date(2026, 12, 21), pozycje=pozycje, nie_sprawdzono=()),
        )

    monkeypatch.setattr(polecenia, "dane_pulpitu", podstawiony)

    tekst = tekst_widoczny(klient.get("/?rok=2026").text)

    assert "Odsetki za zwłokę do 21.12.2026: 89,00 zł." in tekst
    assert "Odsetek za zwłokę program nie liczy" in tekst


def test_pulpit_rok_przyszly_nie_liczy_luk_do_dzis(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane = polecenia.pobierz_dane_pulpitu(ustawienia.cfg, baza_ksiegowa, 2027, kontekst=kontekst_testowy())
    odp = klient.get("/?rok=2027")
    tekst = tekst_widoczny(odp.text)
    assert f"Pulpit — rok {dane.rok}" in tekst
    assert dane.miesiace_bez_wpisow == ()
    assert dane.miesiace_liczone is False
    # Pusta lista luk znaczy tu „nie liczono”, nie „brak luk”.
    assert NAPIS_LUK_NIE_LICZONYCH in tekst
    assert "Brak luk do dziś." not in tekst
    assert klient.get("/?rok=dwa").status_code == 400


def test_pulpit_rok_przyszly_z_wpisami_nie_pokazuje_kompletnosci(klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    """Rok przyszły z wpisami za dwa miesiące: strona nie liczy luk, więc zamiast „2 z 2” i „Brak luk do dziś.”
    pokazuje NIE WIADOMO. Dwa miesiące z wpisami i zero luk to tu tylko dane, nie kompletność."""
    from eliczydlo.kpir.stan import StanKsiegi, StanMiesiaca

    oryginal = polecenia.dane_pulpitu

    def podstawiony(cfg, conn, rok, *, dzisiaj=None):
        return dataclasses.replace(
            oryginal(cfg, conn, rok, dzisiaj=dzisiaj),
            stan=StanKsiegi(
                rok=2025,
                remanent_istnieje=True,
                miesiace=(
                    StanMiesiaca("2025-03", True, Decimal("1000"), Decimal("0")),
                    StanMiesiaca("2025-04", True, Decimal("0"), Decimal("0")),
                ),
            ),
        )

    monkeypatch.setattr(polecenia, "dane_pulpitu", podstawiony)

    tekst = tekst_widoczny(klient.get("/?rok=2027").text)

    assert "2 z 2" not in tekst
    assert "Brak luk do dziś." not in tekst
    assert NAPIS_LUK_NIE_LICZONYCH in tekst


def _tag_formularza(html: str, akcja: str) -> str:
    """Otwierający znacznik `<form>` z podaną `action`, bez reszty strony."""
    poczatek = html.index(f'action="{akcja}"') if f'action="{akcja}"' in html else html.index(f'action="{akcja}?')
    return html[html.rfind("<form", 0, poczatek) : html.index(">", poczatek)]


def test_formularze_zlecen_na_pulpicie_odnawiaja_token(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Biała lista i integralność bazy dostają nowy token po każdej odpowiedzi (`data-nowy-token`, `ui.js`).
    Bez tego drugie sprawdzenie NIP-u idzie tym samym tokenem, który kolejka zapamiętała z pierwszym, więc
    dostaje 409, a przycisk integralności oddaje wynik pierwszego wywołania."""
    html = klient.get("/?rok=2026").text

    assert "data-nowy-token" in _tag_formularza(html, "/zadania/biala-lista")
    assert "data-nowy-token" in _tag_formularza(html, "/pulpit/integralnosc")


def test_pulpit_liczy_terminy_z_dnia_zegara_strony_a_nie_z_zegara_komputera(
    klient, csrf_sesji, ustawienia, zegar, monkeypatch
):
    """„Za N dni” i lista terminów mają jedną datę: dzień z zegara strony."""
    wolane = []
    oryginal = polecenia.dane_pulpitu

    def podglad(cfg, conn, rok, *, dzisiaj=None):
        wolane.append(dzisiaj)
        return oryginal(cfg, conn, rok, dzisiaj=dzisiaj)

    monkeypatch.setattr(polecenia, "dane_pulpitu", podglad)

    assert klient.get("/?rok=2026").status_code == 200
    assert wolane == [zegar().date()]


def test_pulpit_kroki_procesu_to_nawigacja_do_ekranow_ktore_juz_sa(klient, csrf_sesji, ustawienia):
    """Krok jest linkiem wtedy i tylko wtedy, gdy jego ekran jest zarejestrowany
    na stronie dla toru podmiotu; inaczej to napis „wkrótce na stronie”."""
    html = klient.get("/").text
    tekst = tekst_widoczny(html)
    zarejestrowane = {wpis.ekran.klucz: wpis.ekran.sciezka for wpis in klient.app.state.rejestr}
    for etykieta, klucz in pulpit.KROKI:
        if klucz in zarejestrowane and ekrany.dostepny(ekrany_gui.ekran(klucz).tor, ustawienia.cfg):
            assert re.search(rf'href="{re.escape(zarejestrowane[klucz])}\?okres=[0-9]{{4}}-[0-9]{{2}}"', html)
            assert f"{etykieta} (wkrótce na stronie)" not in tekst
        else:
            assert not re.search(rf'href="/{re.escape(klucz)}[?"]', html)
            assert f"{etykieta} (wkrótce na stronie)" in tekst


def test_kroki_pulpitu_zgadzaja_sie_z_oknem():
    """Etykiety i kolejność kroków = `gui/screens/pulpit.py::KROKI`; klucze
    ekranów istnieją w tabeli (klucz nawigacji okna → klucz tabeli)."""
    drzewo = _parsuj(PACKAGE_ROOT / "gui" / "screens" / "pulpit.py")
    kroki_okna = next(
        ast.literal_eval(w.value)
        for w in drzewo.body
        if isinstance(w, ast.AnnAssign) and isinstance(w.target, ast.Name) and w.target.id == "KROKI"
    )
    nawigacja_na_klucz = {e.klucz_nawigacji: e.klucz for e in ekrany_gui.EKRANY}
    oczekiwane = tuple((etykieta, nawigacja_na_klucz[klucz_nawigacji]) for _, klucz_nawigacji, etykieta, _ in kroki_okna)
    assert pulpit.KROKI == oczekiwane


# --- diagnostyka --------------------------------------------------------------


def test_pulpit_uszkodzona_baza_to_ostrzezenie_z_osobnymi_wierszami(klient, csrf_sesji, ustawienia, monkeypatch):
    """Pulpit przy uszkodzonej bazie pokazuje usterki jako ostrzeżenie (klasa `blad`), każda w osobnym wierszu,
    z instrukcją odtworzenia. Zdrowa baza dostaje zwykły komunikat.

    Stary kod oddawał opis jako zwykły wynik w jednym `<span>` bez klasy `blad`, więc dwie linie zlewały się w jeden
    akapit i wyglądały jak udana kontrola. Oczekiwane: klasa `blad` w odpowiedzi i obie usterki w osobnych liniach
    (`<br>` albo osobne elementy), a instrukcja „Nie zapisuj dalej” w tym samym wyniku.
    """
    monkeypatch.setattr(
        polecenia,
        "sprawdz_integralnosc_bazy",
        lambda _cfg, _conn, *, kontekst: "row 1 missing from index\nCHECK constraint failed in t",
    )

    odp = klient.post("/pulpit/integralnosc", data={"csrf": csrf_sesji, "token_operacji": "token-uszkodzona-0123456789"})

    assert odp.status_code == 200
    assert 'class="blad"' in odp.text
    assert '<p class="blad">row 1 missing from index</p>' in odp.text
    assert '<p class="blad">CHECK constraint failed in t</p>' in odp.text
    assert "Nie zapisuj dalej" in odp.text


def test_diagnostyka_nie_twierdzi_nic_przed_uruchomieniem_testu(klient, csrf_sesji):
    odp = klient.get("/centrum/diagnostyka")
    assert odp.status_code == 200
    assert "nie był jeszcze uruchomiony" in tekst_widoczny(odp.text)
    assert not tabele(odp.text)
    assert "Brak zdarzeń w dzienniku." not in tekst_widoczny(odp.text)


@TORY
def test_diagnostyka_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    stan = polecenia.pobierz_diagnostyke(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy())

    odp = klient.get("/centrum/diagnostyka?uruchom=1")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    etykiety = centrum_diagnostyka.ETYKIETA_STATUSU
    oczekiwane = [[p.obszar, etykiety.get(p.status, p.status), _zwin(p.szczegoly)] for p in stan.pozycje]
    # Ostatnia kolumna to minuta sprawdzenia — porównujemy resztę.
    assert [w[:3] for w in tabela[1:]] == oczekiwane
    tekst = tekst_widoczny(odp.text)
    assert "nie był jeszcze uruchomiony" not in tekst
    assert _zwin(f"Automat pobierania KSeF: {stan.automat.komunikat}") in tekst
    assert f"Zdarzenia (24h): {stan.zdarzenia_24h}." in tekst or "brak zdarzeń" in tekst
    assert "Certyfikat KSeF" in tekst
    for incydent in stan.nieudane_operacje or ("Brak zdarzeń w dzienniku.",):
        assert _zwin(incydent) in tekst


@pytest.mark.parametrize("format_hasla", ["dpapi", "systemd-credentials"])
def test_diagnostyka_nazywa_format_hasla_p12(klient, csrf_sesji, ustawienia, monkeypatch, format_hasla):
    """Kafel hasła .p12 mówi, CZYM zaszyfrowano (`haslo_p12_format`), a nie zawsze „DPAPI”: na serwerze
    szyfrogram to poświadczenie systemd. Okno pokazuje ten sam napis."""
    from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka

    stan = uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=False,
        certyfikat_srodowisko="test",
        certyfikat_wygasa_tekst="",
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=True,
        haslo_p12_format=format_hasla,
    )
    monkeypatch.setattr(uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)

    odp = klient.get("/centrum/diagnostyka?uruchom=1")

    assert odp.status_code == 200
    assert f"Format zapisu hasła .p12: zaszyfrowane ({format_hasla})." in tekst_widoczny(odp.text)


def test_diagnostyka_certyfikat_w_systemd_mowi_tylko_to_co_wiadomo(klient, csrf_sesji, ustawienia, monkeypatch):
    """Strona pisze to samo co okno: certyfikat w poświadczeniach systemd nie jest widoczny w tym procesie.
    Gdzie leży, program nie sprawdził, więc strona nie twierdzi, że w poświadczeniach workera."""
    from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka

    stan = uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=False,
        certyfikat_srodowisko="test",
        certyfikat_wygasa_tekst="",
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=True,
        haslo_p12_format="systemd-credentials",
        niesprawdzono_w_procesie=True,
    )
    monkeypatch.setattr(uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)

    odp = klient.get("/centrum/diagnostyka?uruchom=1")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert (
        "Certyfikat KSeF (test): nie sprawdzono w tym procesie, "
        "bo źródłem sekretów są poświadczenia systemd, a certyfikatu nie widać w tym procesie."
    ) in tekst
    assert "poświadczeniach workera" not in tekst


def test_diagnostyka_adapter_czyta_automat_z_dziennika(ustawienia, baza_ksiegowa):
    """Regresja z dnia P: adapter podawał `datetime.now` bez
    strefy, a znacznik `ksef_pull_koniec` w dzienniku jest w UTC z `Z`."""
    baza_ksiegowa.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, source) VALUES ('ksef_pull_koniec', 'ksef', 'test')"
    )
    baza_ksiegowa.commit()

    stan = polecenia.pobierz_diagnostyke(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy())

    assert stan.automat_blad == ""
    assert stan.automat.ostatni_udany_pull is not None
    automat = next(p for p in stan.pozycje if p.obszar == "Automat KSeF")
    assert "Nie udało się sprawdzić" not in automat.szczegoly


def test_diagnostyka_pokazuje_incydenty_z_dziennika(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    baza_ksiegowa.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, source, reason) "
        "VALUES ('kpir.zaksieguj.nieudana', 'kpir_wpis', 'web', 'zly NIP')"
    )
    baza_ksiegowa.commit()
    stan = polecenia.pobierz_diagnostyke(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy())
    assert stan.nieudane_operacje
    tekst = tekst_widoczny(klient.get("/centrum/diagnostyka?uruchom=1").text)
    for incydent in stan.nieudane_operacje:
        assert _zwin(incydent) in tekst
    assert "kpir.zaksieguj.nieudana" in tekst


@pokrywa_mutacje("ponow_zalegle_pliki")
def test_diagnostyka_zapisuje_zalegle_pliki_przyciskiem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path, monkeypatch
):
    """Przycisk „Zapisz zaległe pliki” na stronie zapisuje plik, którego zapis padł, bez wiersza poleceń.

    Plik UPO zostaje w `plik_oczekujacy` po awarii `os.replace` (cel otwarty w innym programie).
    Na starym kodzie trasy nie ma, więc POST kończy się 404 i plik nie wraca na dysk."""
    cel = tmp_path / "UPO.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty_do_zapisu)
    with pytest.raises(PlikWynikuError):
        zapisz_wpis_z_plikiem(
            baza_ksiegowa, operacja="test_zapis", encja="test_plik", sciezka=cel, bajty=b"<UPO/>"
        )
    monkeypatch.undo()

    odp = klient.post(
        "/centrum/diagnostyka/zalegle-pliki", data={"csrf": csrf_sesji, "token_operacji": TOKEN}
    )

    assert odp.status_code == 200, odp.text
    assert cel.read_bytes() == b"<UPO/>"
    assert str(cel) in odp.text
    assert uslugi_eksport.zalegle_pliki(baza_ksiegowa) == []


@pokrywa_mutacje("ponow_zalegle_pliki")
def test_zalegle_pliki_drugie_klikniecie_zapisuje_po_odnowieniu_tokenu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path, monkeypatch
):
    """Po nieudanym zapisie przycisk „Zapisz zaległe pliki” wraca z nowym tokenem, więc drugie kliknięcie zapisuje plik.

    Pierwsze wysłanie pada na zablokowanym `os.replace`: odpowiedź mówi o błędzie, a nie o pustej kolejce, i niesie
    nowy token w polu o tym samym id co na formularzu. Drugie wysłanie z tym tokenem, po odblokowaniu, zapisuje plik.
    Na starym kodzie odpowiedź nie niesie tokenu, więc drugie kliknięcie trafia w zapamiętany wynik pierwszego."""
    cel = tmp_path / "UPO.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty_do_zapisu)
    with pytest.raises(PlikWynikuError):
        zapisz_wpis_z_plikiem(
            baza_ksiegowa, operacja="test_zapis", encja="test_plik", sciezka=cel, bajty=b"<UPO/>"
        )

    pierwsze = klient.post(
        "/centrum/diagnostyka/zalegle-pliki", data={"csrf": csrf_sesji, "token_operacji": TOKEN}
    )

    assert pierwsze.status_code == 200, pierwsze.text
    assert "Nie udało się zapisać" in pierwsze.text
    assert "Nie ma plików czekających na zapis." not in pierwsze.text
    assert not cel.exists()
    nowy = re.search(r'<input[^>]*id="tok-zalegle"[^>]*value="([^"]+)"', pierwsze.text)
    assert nowy is not None, pierwsze.text
    monkeypatch.undo()

    drugie = klient.post(
        "/centrum/diagnostyka/zalegle-pliki", data={"csrf": csrf_sesji, "token_operacji": nowy.group(1)}
    )

    assert drugie.status_code == 200, drugie.text
    assert cel.read_bytes() == b"<UPO/>"
    assert uslugi_eksport.zalegle_pliki(baza_ksiegowa) == []
