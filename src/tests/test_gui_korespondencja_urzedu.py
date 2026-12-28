"""Okno „Korespondencja z urzędem”: listy wyboru zaczynają się od pozycji „wybierz”, więc program nie zgaduje
terminu ani podstawy, a OK nie przechodzi bez wyboru i wpisanych pól. Prawdziwy dialog, mockowany jest wyłącznie
`exec` (pętla modalna zawiesiłaby bieg), a OK idzie przez prawdziwe `accept` z walidacją. Zapis idzie przez tę samą
funkcję co CLI i strona, a asercje czytają wiersz świeżym połączeniem."""

from __future__ import annotations

import types

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QDialog

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.screens import korespondencja_urzedu as ekran_modul
from eliczydlo.gui.screens.korespondencja_urzedu import EkranKorespondencjiUrzedu
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, zapytanie: str) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _zatwierdz_dialog(monkeypatch: pytest.MonkeyPatch, wartosci: dict[str, str]) -> None:
    """Pola ustawia się tak, jak zrobiłby to użytkownik, a OK idzie przez prawdziwe `accept` dialogu, więc
    walidacja działa jak w programie. Pole, którego nie ma w `wartosci`, zostaje z wartością domyślną dialogu."""

    def _exec(self) -> QDialog.DialogCode:
        for nazwa, wartosc in wartosci.items():
            pole = self._pola[nazwa]
            if isinstance(pole, QComboBox):
                # Pozycji bez danych nie wolno pominąć po cichu: indeks -1 przeszedłby przez accept jako brak wyboru.
                indeks = pole.findData(wartosc)
                assert indeks > 0, f"{nazwa}: w liście nie ma pozycji {wartosc!r}"
                pole.setCurrentIndex(indeks)
            else:
                pole.setText(wartosc)
        self.accept()
        return QDialog.DialogCode.Accepted if self.result() else QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_modul._FormularzDialog, "exec", _exec)


def _przechwyc_ostrzezenia(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Zamiast modalnego okna zbiera tekst, który użytkownik zobaczyłby po odrzuceniu OK."""
    teksty: list[str] = []

    def _warning(_rodzic, _tytul, tekst, *_args):
        teksty.append(tekst)

    monkeypatch.setattr(ekran_modul, "QMessageBox", types.SimpleNamespace(warning=_warning))
    return teksty


def _wniosek(sciezka_bazy) -> None:
    """Wniosek złożony 15.01.2027 (termin wydania 15.04.2027), bez wydania i doręczenia."""
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ordynacja.zapisz_interpretacje(
            conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15"
        )
    finally:
        conn.close()


def _wezwanie_i_odpowiedz(sciezka_bazy) -> int:
    """Wezwanie z terminem i odpowiedź wysłana e-doręczeniem bez dowodu otrzymania. Zwraca id odpowiedzi."""
    conn = db.polacz(sciezka_bazy)
    try:
        wezwanie = uslugi_ordynacja.zapisz_pismo_organu(
            conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd testowy", znak="WEZ.1",
            sposob="bezposrednio", data_zdarzenia="2027-03-10", termin_rodzaj="dni", termin_liczba=7,
        )
        return uslugi_ordynacja.zapisz_pismo_organu(
            conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd testowy", znak="ODP.1",
            sposob="e_doreczenie", data_zdarzenia="2027-03-12", odpowiedz_na=wezwanie,
        )
    finally:
        conn.close()


def test_pismo_bez_terminu_z_okna_zapisuje_pismo_bez_terminu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    # „bez terminu” to zwykły wybór: program nie zakłada terminu, więc trzeba go wskazać. Liczba jest opcjonalna.
    _zatwierdz_dialog(monkeypatch, {
        "organ": "Urząd Skarbowy testowy", "znak": "WSO.1", "sposob": "bezposrednio",
        "zdarzenie": "2027-03-10", "termin_rodzaj": "", "termin_liczba": "",
    })

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PISMO,
    ):
        ekran._dodaj_pismo()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT termin_rodzaj, termin_liczba FROM pismo_organu") == [(None, None)]


def test_schemat_promotora_z_okna_bez_podstawy_zapisuje_schemat(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    # Rola i podstawa to wybory: promotor wskazuje „nie dotyczy” dla podstawy, bo jej nie wpisuje.
    _zatwierdz_dialog(monkeypatch, {"rola": "promotor", "podstawa": "", "zdarzenie": "2027-03-10"})

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_MDR_SCHEMAT,
    ):
        ekran._dodaj_schemat()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT rola, podstawa, data_zdarzenia FROM mdr_informacja") == [
        ("promotor", None, "2027-03-10")
    ]


def test_dowod_otrzymania_bez_wyboru_i_daty_nie_zapisuje_wiersza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    odpowiedz = _wezwanie_i_odpowiedz(sciezka_bazy)
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._pisma) == 2, timeout=5000)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    dowod = f"SELECT dowod_otrzymania FROM pismo_organu WHERE id = {odpowiedz}"

    # Samo OK: nie wybrano odpowiedzi i nie wpisano daty. Dialog nie przechodzi i dowód się nie zapisuje.
    _zatwierdz_dialog(monkeypatch, {})
    ekran._dowod_otrzymania()
    assert ostrzezenia == [
        "Uzupełnij: Odpowiedź wysłana e-doręczeniem; Data dowodu otrzymania (RRRR-MM-DD)."
    ]
    assert _z_dysku(sciezka_bazy, dowod) == [(None,)]

    # Wybrana odpowiedź, bez daty: nadal nic nie zapisuje.
    _zatwierdz_dialog(monkeypatch, {"wpis_id": str(odpowiedz)})
    ekran._dowod_otrzymania()
    assert ostrzezenia[-1] == "Uzupełnij: Data dowodu otrzymania (RRRR-MM-DD)."
    assert _z_dysku(sciezka_bazy, dowod) == [(None,)]
    assert len(zapadka_okien_bledu) == 0


def test_dowod_otrzymania_z_wyborem_i_data_zapisuje_dowod(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    odpowiedz = _wezwanie_i_odpowiedz(sciezka_bazy)
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._pisma) == 2, timeout=5000)

    # Odpowiedź wysłana 12.03.2027, dowód otrzymania 13.03.2027: dowód zachowuje termin (art. 12 § 6 pkt 1).
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_DOWOD_OTRZYMANIA,
    ):
        _zatwierdz_dialog(monkeypatch, {"wpis_id": str(odpowiedz), "data_dowodu": "2027-03-13"})
        ekran._dowod_otrzymania()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(
        sciezka_bazy, f"SELECT dowod_otrzymania FROM pismo_organu WHERE id = {odpowiedz}"
    ) == [("2027-03-13",)]


def test_pismo_z_terminem_tekstowym_pokazuje_ostrzezenie_i_nie_zapisuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # "14 dni" w polu liczby to pomyłka wpisu. Dawniej `int()` rzucaą ValueError w oknie, a pismo przepada.
    # Teraz: jedno ostrzeżenie, żadnego wiersza w bazie.
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    _zatwierdz_dialog(monkeypatch, {
        "organ": "Urząd Skarbowy testowy", "znak": "WSO.1", "sposob": "bezposrednio",
        "zdarzenie": "2027-03-10", "termin_rodzaj": "dni", "termin_liczba": "14 dni",
    })

    ekran._dodaj_pismo()

    assert len(zapadka_okien_bledu) == 0
    assert len(ostrzezenia) == 1
    assert _z_dysku(sciezka_bazy, "SELECT COUNT(*) FROM pismo_organu") == [(0,)]


def test_wniosek_z_dniami_tekstowymi_pokazuje_ostrzezenie_i_nie_zapisuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Pole dni wyłączonych z domyślnym "0" zmienione na "14 dni": okno pokazuje komunikat, a wniosek nie zapisuje się.
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    _zatwierdz_dialog(monkeypatch, {
        "znak": "DKIS-1", "zakres": "VAT", "data_zlozenia": "2027-01-15", "dni_wylaczone": "14 dni",
    })

    ekran._dodaj_interpretacje()

    assert len(zapadka_okien_bledu) == 0
    assert len(ostrzezenia) == 1
    assert _z_dysku(sciezka_bazy, "SELECT COUNT(*) FROM interpretacja_indywidualna") == [(0,)]


def test_wydanie_interpretacji_bez_wyboru_i_daty_nie_zapisuje_wiersza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _wniosek(sciezka_bazy)
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._interpretacje) == 1, timeout=5000)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)

    _zatwierdz_dialog(monkeypatch, {})
    ekran._wydanie_interpretacji()
    assert ostrzezenia == [
        "Uzupełnij: Wniosek; Data wydania (przy e-doręczeniu dzień dowodu wysłania, RRRR-MM-DD)."
    ]
    assert _z_dysku(sciezka_bazy, "SELECT data_wydania FROM interpretacja_indywidualna") == [(None,)]

    _zatwierdz_dialog(monkeypatch, {"wpis_id": "1"})
    ekran._wydanie_interpretacji()
    assert ostrzezenia[-1] == "Uzupełnij: Data wydania (przy e-doręczeniu dzień dowodu wysłania, RRRR-MM-DD)."
    assert _z_dysku(sciezka_bazy, "SELECT data_wydania FROM interpretacja_indywidualna") == [(None,)]
    assert len(zapadka_okien_bledu) == 0


def test_wydanie_interpretacji_z_wyborem_i_data_zapisuje_wydanie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _wniosek(sciezka_bazy)
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._interpretacje) == 1, timeout=5000)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_WYDANIE_INTERPRETACJI,
    ):
        _zatwierdz_dialog(monkeypatch, {"wpis_id": "1", "data_wydania": "2027-04-10"})
        ekran._wydanie_interpretacji()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT data_wydania FROM interpretacja_indywidualna") == [("2027-04-10",)]


def test_wiersz_interpretacji_w_oknie_pokazuje_zamkniecie_a_nie_milczenie(watek_gotowy):
    _cfg, _watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ordynacja.zapisz_interpretacje(
            conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15"
        )
        uslugi_ordynacja.zamknij_wniosek(
            conn, kontekst_testowy(), wpis_id=1, zamkniecie="bez_rozpatrzenia", data_zamkniecia="2027-02-01"
        )
        interpretacja = podatki_ordynacja.lista_interpretacji(conn, ksiegi_handlowe=False)[0]
    finally:
        conn.close()
    # Kolumny: Nr, Znak, Złożony, Opłata 40 zł do, Termin wydania, Wydana, Doręczona, Stan, Milcząca od,
    # Ochrona do, Unieważnienie.
    wiersz = EkranKorespondencjiUrzedu._wiersz_interpretacji(interpretacja)
    # Złożenie 15.01.2027 + 7 dni (art. 14f § 1 OP) = 22.01.2027.
    assert wiersz[3] == "2027-01-22"
    assert wiersz[5] == "brak"
    assert wiersz[7] == "zamknięty: bez rozpatrzenia (art. 14g § 1) z dnia 2027-02-01"
    assert wiersz[8] == "nie dotyczy"
    assert wiersz[10] == "—"


def test_wiersz_pisma_w_oknie_pokazuje_doreczenie_zastepcze_dopoki_nie_ma_odbioru(watek_gotowy):
    _cfg, _watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ordynacja.zapisz_pismo_organu(
            conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd", znak="WSO.1",
            sposob="awizo", data_zdarzenia="2027-02-01",
        )
        bez_odbioru = EkranKorespondencjiUrzedu._wiersz_pisma(podatki_ordynacja.lista_pism(conn)[0])
        uslugi_ordynacja.zapisz_odbior_pisma(conn, kontekst_testowy(), wpis_id=1, data_odebrania="2027-02-09")
        z_odbiorem = EkranKorespondencjiUrzedu._wiersz_pisma(podatki_ordynacja.lista_pism(conn)[0])
    finally:
        conn.close()
    # Awizo 01.02.2027 bez odbioru: doręczenie zastępcze 15.02.2027 (art. 150 § 4). Odbiór 09.02.2027 daje doręczenie tego dnia.
    # Kolumna „Doręczenie” to indeks 6 wiersza.
    assert bez_odbioru[6] == "2027-02-15, zastępcze, brak daty odbioru"
    assert z_odbiorem[6] == "2027-02-09"


def test_rodzaj_szczegolne_w_oknie_opisuje_ppd1_jako_osobny_wzor(qtbot):
    # DU/2026/1275 ma osobne druki: PPS-1 (pełnomocnictwo szczególne) i PPD-1 (do doręczeń).
    # Opis rodzaju nie może przypisywać pełnomocnictwa do doręczeń do PPS-1.
    dialog = ekran_modul._FormularzDialog("Pełnomocnictwo", [("rodzaj", "Rodzaj", ekran_modul._RODZAJE, "")])
    qtbot.addWidget(dialog)
    combo = dialog._pola["rodzaj"]
    assert isinstance(combo, QComboBox)
    opis = combo.itemText(combo.findData("szczegolne"))
    assert opis.startswith("pełnomocnictwo szczególne (PPS-1, DU/2026/1275)")
    assert "do doręczeń osobny wzór PPD-1" in opis


def test_uniewaznienie_pelnomocnictwa_z_oknem_zapisuje_powod(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ordynacja.zapisz_pelnomocnictwo(
            conn, kontekst_testowy(), rodzaj="ogolne", pelnomocnik="Anna", zakres="wszystko", data_od="2027-01-01"
        )
    finally:
        conn.close()
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._pelnomocnictwa) == 1, timeout=5000)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_UNIEWAZNIJ,
    ):
        _zatwierdz_dialog(monkeypatch, {"wpis_id": "1", "data_uniewaznienia": "2027-02-01", "powod": "zły zakres"})
        ekran._uniewaznij_pelnomocnictwo()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT uniewazniono, powod_uniewazniania FROM pelnomocnictwo") == [
        ("2027-02-01", "zły zakres")
    ]
