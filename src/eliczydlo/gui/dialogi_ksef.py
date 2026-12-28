"""Okna dialogowe ekranu Faktury zakupu: pobranie z KSeF na żądanie, z
datą początkową i raportem „co nowego od ostatniego uruchomienia”, oraz
zaksięgowanie faktury do KPIR przez warstwę `uslugi`.

- `PobierzZKSeFDialog` — zbiera opcjonalną datę początkową PRZED
  wywołaniem `polecenia.wykonaj_ksef_pull` (wątek roboczy). Data
  domyślnie WYŁĄCZONA (checkbox) — wyłączona oznacza "użyj punktu
  ciągłości zapisanego przez poprzedni pull" (`ksef.pull._punkt_startowy`),
  nie "od początku działalności"; ten dialog niczego nie zgaduje ani nie
  liczy, tylko przekazuje `None` albo wybraną datę.

- `RaportPullDialog` — "co nowego od ostatniego uruchomienia" (zakres
  zadania): pokazuje `ksef.pull.WynikPull` gotowy z wątku roboczego
  (okno dat, liczby nowych/kwarantanna/pominiętych) — nie liczy niczego
  samodzielnie, tylko układa gotowe pola w widocznych etykietach.

- `ZaksiegujZakupDialog` — zbiera parametry księgowania (miesiąc,
  kolumna kosztu, prawo do odliczenia VAT, proporcja, środek trwały)
  PRZED wywołaniem `polecenia.zaksieguj_fakture_zakupu`
  (`uslugi.kpir.zaksieguj_zakup_i_eksportuj` pod spodem — inwariant
  eksportu audytowego). Proporcja odliczenia wpisywana jako ułamek albo z znakiem % (0,5 albo 50%) i
  zamieniana na ułamek WYŁĄCZNIE przez `core.kwoty.parsuj_proporcje_ulamek`
  (domena) — ten dialog sam nie dzieli przez 100.

- `DokonczenieKsiegowaniaDialog` — pyta PRZED `polecenia.dokoncz_ksiegowanie`: o termin płatności w torze
  ksiąg rachunkowych, bo dekret zakłada rozrachunek z odbiorcą (to samo pytanie, co `--termin` w
  wierszu poleceń; reguła 4), oraz o GTU i TP, gdy faktura nie ma ich zapisanych. Pola startują puste —
  reguła 5.

- `PotwierdzenieZmianySrodowiskaDialog` — ekran Ustawienia: pyta o
  świadome potwierdzenie PRZED przełączeniem środowiska KSeF `test`/
  `prod` w pasku. Podklasa `dialogi.OknoPotwierdzenia` (ten sam wzorzec
  co `dialogi_jpk.PotwierdzenieWysylkiJPKDialog` — patrz jego docstring
  „Dlaczego osobne okno"), zamiast wymyślać drugi dialog potwierdzenia.
  Zdanie w bannerze pochodzi WYŁĄCZNIE z `uslugi.ustawienia
  .ostrzezenie_zmiany_srodowiska` (czysty predykat/opis) — ten dialog
  sam nie decyduje, czym straszyć, tak samo jak nie decyduje o tym CLI
  (`ksef pull`, `ksef dosylka`, `faktury wystaw`, `jpk wyslij` z jawnym
  `--srodowisko` — cztery polecenia, nie dwa),
  które woła tę samą funkcję (reguła 4)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import TYPE_CHECKING, TypedDict

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (

    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import BladFormularzaFakturyError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import (
    formatuj_kwote,
    formatuj_procent,
    parsuj_kwote,
    parsuj_liste_id,
    parsuj_proporcje_ulamek,
)
from eliczydlo.faktury.model import STAWKI_RAPORTU_KASY, etykieta_stawki_raportu_kasy
from eliczydlo.faktury.wystaw import PodsumowaniePonowienia
from eliczydlo.gui.dialogi import OknoPotwierdzenia, PowlokaEkranu
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.kpir.reguly import RegulaZakupu
from eliczydlo.ksef.widok import WierszFakturyZakupu
from eliczydlo.kursy.nbp import WynikKursu
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat.model import OPISY_PODSTAW_CZESCIOWEGO
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN
from eliczydlo.uslugi.ustawienia import ostrzezenie_zmiany_srodowiska

if TYPE_CHECKING:
    # Decimal tylko w adnotacji pola `ParametryZakupuZagranicznego`; okno nie liczy na kwotach.
    from decimal import Decimal

#: (kod kolumny KPIR, etykieta) — te same cztery kody co
#: `kpir.model.zaksieguj_fakture_zakupu(kolumna_kosztu=...)` dopuszcza
#: (`_KOLOMNY_KOSZTU` domenowe); wybór kolumny jest decyzją księgową
#: użytkownika (docstring domenowy: "program nie zastępuje osądu"), ten
#: dialog tylko nazywa opcje, nie decyduje za nikogo.
_KOLUMNY_KOSZTU: tuple[tuple[str, str], ...] = (
    ("12", "12 — towary/materiały"),
    ("13", "13 — koszty uboczne zakupu"),
    ("14", "14 — wynagrodzenia"),
    ("15", "15 — pozostałe wydatki"),
)

#: (kod przyczyny, etykieta) korekty zakupu z KSeF (art. 22 ust. 7c ustawy o PIT). `None` to zwykła faktura.
#: Przyczynę wybiera człowiek: program nie zgaduje, czy to błąd rachunkowy, i bez wyboru przy korekcie odmawia.
_PRZYCZYNY_KOREKTY: tuple[tuple[str | None, str], ...] = (
    (None, "nie dotyczy (zwykła faktura)"),
    ("blad_rachunkowy", "błąd rachunkowy albo oczywista omyłka: koszt w miesiącu faktury pierwotnej (gdy ten miesiąc jest zamknięty: wpis w miesiącu otrzymania, poprawa w PIT)"),
    ("pozostale", "pozostałe: koszt w miesiącu otrzymania korekty (art. 22 ust. 7c)"),
)

#: (kod, etykieta) — kategorie samochodu z art. 23 ust. 1 pkt 4, których limit stosuje też pkt 47a
#: (ust. 5e dla a). Limity z rejestru reguł na dzień okna.
def _kategorie_leasingu(dzis: date) -> tuple[tuple[str, str], ...]:
    limit_a = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_A, dzis)
    limit_b = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_B, dzis)
    limit_c = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_C, dzis)
    return (
        ("a", f"a — {limit_a} zł (także pojazd elektryczny i wodorowy)"),
        ("b", f"b — {limit_b} zł (emisja CO2 poniżej 50 g/km)"),
        ("c", f"c — {limit_c} zł (emisja CO2 od 50 g/km)"),
    )


def _wybor_stawek_vat(dzis: date) -> list[tuple[str, str]]:
    """Stawki VAT do wyboru: 23, 8 i 5 % z rejestru reguł na dzień."""
    podstawowa = rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_PODSTAWOWA, dzis)
    obnizona = rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_OBNIZONA_8, dzis)
    obnizona_5 = rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_OBNIZONA_5, dzis)
    return [
        ("", "— wybierz —"),
        (podstawowa, f"{podstawowa} %"),
        (obnizona, f"{obnizona} %"),
        (obnizona_5, f"{obnizona_5} %"),
    ]


def _wybor_stawek_raportu_kasy(dzis: date) -> list[tuple[str, str]]:
    """Stawki raportu kasy do wyboru (`STAWKI_RAPORTU_KASY`): 23, 8 i 5 % z rejestru, 0 % i zw bez znaku %."""
    return [("", "— wybierz —"), *((s, etykieta_stawki_raportu_kasy(s, dzis)) for s in STAWKI_RAPORTU_KASY)]


_ODLICZENIA: tuple[tuple[str, str], ...] = (
    ("pelne", "pełne"),
    ("czesciowe", "częściowe (proporcja)"),
    ("brak", "brak prawa do odliczenia"),
)
#: Wartość pierwszej pozycji „— wybierz —” w zaksięgowaniu zakupu. Nie jest ani prawem, ani „z przepisu” (`None`).
_BEZ_WYBORU_ODLICZENIA = "bez-wyboru"
#: Wartość pierwszej pozycji „— wybierz —” w kolumnie kosztu zakupu. Program nie wybiera kolumny za człowieka.
_BEZ_WYBORU_KOLUMNA = "bez-wyboru"
#: Źródła proporcji przy częściowym odliczeniu (migracja 0407): kody i opisy z `rejestr_vat.model`, jedno miejsce.
_ZRODLA_PROPORCJI: tuple[tuple[str, str], ...] = tuple(OPISY_PODSTAW_CZESCIOWEGO.items())

#: Księgowanie zakupu: pusty wybór to prawo z przepisu według dnia wpływu (`uslugi.kpir`), tak jak CLI i strona.
_ODLICZENIA_ZAKUPU: tuple[tuple[str | None, str], ...] = (
    (None, "z przepisu (czynny: pełne, zwolniony: brak)"),
    *_ODLICZENIA,
)


class PobierzZKSeFDialog(QDialog):
    def __init__(self, srodowisko: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pobierz faktury zakupu z KSeF")

        etykieta_srodowisko = QLabel(f"Środowisko: {srodowisko.upper()}")
        etykieta_srodowisko.setObjectName("pull_srodowisko")

        self._checkbox_od_daty = QCheckBox("Ustaw datę początkową ręcznie")
        self._data_od = QDateEdit(QDate.currentDate())
        self._data_od.setCalendarPopup(True)
        self._data_od.setEnabled(False)
        self._checkbox_od_daty.toggled.connect(self._data_od.setEnabled)

        opis = QLabel(
            "Bez zaznaczenia pobieranie zaczyna się od punktu ciągłości "
            "zapamiętanego po poprzednim pobraniu (albo od początku "
            "działalności, jeśli to pierwsze pobranie)."
        )
        opis.setWordWrap(True)

        formularz = QFormLayout()
        formularz.addRow(etykieta_srodowisko)
        formularz.addRow(self._checkbox_od_daty, self._data_od)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_pobierz = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_pobierz.setText("Pobierz")
        przycisk_pobierz.setProperty("rola", "glowny")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od_daty(self):
        """`None`, jeśli checkbox nie zaznaczony — `polecenia.wykonaj_ksef_pull`
        interpretuje `None` jako "użyj punktu ciągłości", tak samo jak
        `ksef.pull.pull(od_daty=None)`."""
        if not self._checkbox_od_daty.isChecked():
            return None
        return self._data_od.date().toPython()


class RaportPullDialog(QDialog):
    """"Co nowego od ostatniego uruchomienia" — karmiony
    WYŁĄCZNIE gotowym `WynikPull` z wątku roboczego, nic tu nie jest
    liczone."""

    def __init__(self, wynik: WynikPull, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pobrano z KSeF")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(f"Okno: {wynik.okno_od.isoformat()} → {wynik.okno_do.isoformat()}")
        )

        if wynik.bez_zmian:
            uklad.addWidget(QLabel("<b>Brak nowych faktur od ostatniego uruchomienia.</b>"))
        else:
            uklad.addWidget(QLabel(f"<b>Nowe faktury: {len(wynik.nowe)}</b>"))
            uklad.addWidget(QLabel(f"<b>Kwarantanna (błąd XSD): {len(wynik.kwarantanna)}</b>"))

        uklad.addWidget(QLabel(f"Pominięte (już znane): {wynik.juz_znane_pominiete}"))
        uklad.addWidget(QLabel(f"Konflikt z rejestrem dokumentów (nie wstawiono): {len(wynik.konflikty_rejestru)}"))
        uklad.addWidget(QLabel(f"Nieznany rodzaj faktury (nie wstawiono): {len(wynik.nieznany_rodzaj)}"))
        uklad.addWidget(QLabel(f"Skrót nie zgadza się z KSeF (bez zmian w bazie, osobno od XSD): {len(wynik.skrot_niezgodny)}"))
        uklad.addWidget(QLabel(f"Naprawione (zgodny skrót z KSeF): {len(wynik.naprawione)}"))
        # Ten sam komunikat co w CLI (`__main__.py`) i na stronie, z wielką literą jak pozostałe etykiety okna.
        uklad.addWidget(QLabel(
            f"Naprawa skrótu nieudana (wiersz bez zmian, pobranie nie przerwane): {len(wynik.naprawa_bledy)}"
        ))

        #: bliźniak /, ten sam mechanizm — `ostrzezenia_bezpieczenstwa`
        # jedzie w `WynikPull` od (usunięty stamtąd `print` w
        # `core/sekrety.py`), a CLI je już wypisuje
        # (`__main__.py::_polecenie_ksef_pull`). Pull już się WYKONAŁ, więc to
        # OSTRZEŻENIE, nigdy blokada.
        for ostrzezenie in wynik.ostrzezenia_bezpieczenstwa:
            etykieta = QLabel(f"⚠ OSTRZEŻENIE (sekrety): {ostrzezenie}")
            etykieta.setWordWrap(True)
            uklad.addWidget(etykieta)

        if (
            wynik.nowe or wynik.kwarantanna or wynik.konflikty_rejestru or wynik.nieznany_rodzaj or wynik.skrot_niezgodny
            or wynik.naprawione or wynik.naprawa_bledy
        ):
            lista = QListWidget()
            lista.setObjectName("pull_raport_lista")
            for nr in wynik.nowe:
                lista.addItem(f"NOWA        {nr}")
            for nr in wynik.kwarantanna:
                lista.addItem(f"KWARANTANNA {nr}")
            for opis in wynik.konflikty_rejestru:
                lista.addItem(f"KONFLIKT    {opis}")
            for opis in wynik.nieznany_rodzaj:
                lista.addItem(f"NIEZNANY RODZAJ {opis}")
            for nr in wynik.naprawione:
                lista.addItem(f"NAPRAWIONA  {nr}")
            for opis in wynik.skrot_niezgodny:
                lista.addItem(f"SKRÓT       {opis}")
            for opis in wynik.naprawa_bledy:
                lista.addItem(f"NAPRAWA BŁĄD {opis}")
            uklad.addWidget(lista)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setProperty("rola", "glowny")
        przyciski.accepted.connect(self.accept)
        uklad.addWidget(przyciski)


def _samochod_z_pol(combo: QComboBox, pole_wartosci: QLineEdit):
    """Rodzaj zakupu samochodu (`ubezpieczenie`, `uzywanie_mieszane`, `poza_majatkiem`, `bez_limitu`) i wartość samochodu
    do ubezpieczenia (tylko przy składce) z art. 23 ust. 1 pkt 46, 46a i 47. Bez wyboru dwa `None`. Kwotę parsuje
    `core.kwoty.parsuj_kwote`; błędny tekst rzuca `NieprawidloweDaneError`. Wspólne dla zakupu z KSeF i zagranicznego."""
    rodzaj = combo.currentData()
    wartosc = pole_wartosci.text().strip()
    if rodzaj is None and not wartosc:
        return None, None
    return rodzaj, parsuj_kwote(wartosc) if wartosc else None


class ZaksiegujZakupDialog(QDialog):
    def __init__(
        self,
        wiersz: WierszFakturyZakupu,
        parent: QWidget | None = None,
        regula: RegulaZakupu | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zaksięguj fakturę zakupu {wiersz.numer_faktury}")

        self._pole_miesiac = QLineEdit(wiersz.data_wystawienia[:7])
        self._pole_miesiac.setToolTip("Format RRRR-MM — miesiąc księgi, do którego trafi wpis.")

        self._combo_kolumna = QComboBox()
        # Start bez wyboru: kolumna KPiR to decyzja księgowa, bez niej Zaksięguj jest zablokowane.
        self._combo_kolumna.addItem("— wybierz —", _BEZ_WYBORU_KOLUMNA)
        for kod, etykieta in _KOLUMNY_KOSZTU:
            self._combo_kolumna.addItem(etykieta, kod)

        self._combo_odliczenie = QComboBox()
        # Start bez wyboru: prawo do odliczenia zmienia księgę, więc bez decyzji Zaksięguj jest zablokowane.
        # Kliknięcie bez zmian nie może zapisać 100 % VAT, np. przy paliwie z użytkiem mieszanym.
        self._combo_odliczenie.addItem("— wybierz —", _BEZ_WYBORU_ODLICZENIA)
        for kod_prawa, etykieta in _ODLICZENIA_ZAKUPU:
            self._combo_odliczenie.addItem(etykieta, kod_prawa)

        self._pole_proporcja = QLineEdit()
        self._pole_proporcja.setPlaceholderText("np. 0,5 albo 50% — tylko dla odliczenia częściowego")
        self._pole_proporcja.setEnabled(False)
        self._combo_podstawa = QComboBox()
        self._combo_podstawa.addItem("— wybierz źródło —", "")
        for kod, etykieta in _ZRODLA_PROPORCJI:
            self._combo_podstawa.addItem(etykieta, kod)
        self._combo_podstawa.setEnabled(False)

        self._checkbox_srodek_trwaly = QCheckBox("Faktura dotyczy środka trwałego")
        self._checkbox_oryginal_spoza = PoleWyboruZawijane(
            "Oryginał spoza programu: korekta zmniejsza koszt faktury spoza KSeF albo ujętej przed programem, koszt był "
            "ujęty w KPiR (przy błędzie rachunkowym w miesiącu podaj miesiąc pierwotnego kosztu)"
        )

        # Opłata za samochód osobowy: leasing, najem lub dzierżawa (art. 23 ust. 1 pkt 47a).
        self._checkbox_leasing = PoleWyboruZawijane("Opłata za samochód osobowy: leasing, najem lub dzierżawa (pkt 47a)")
        self._pole_leasing_wartosc = QLineEdit()
        self._pole_leasing_wartosc.setPlaceholderText("wartość samochodu z VAT nieodliczonym w zł, np. 200000")
        self._combo_leasing_kategoria = QComboBox()
        self._combo_leasing_kategoria.addItem("— wybierz —", None)
        for kod, etykieta in _kategorie_leasingu(date.today()):
            self._combo_leasing_kategoria.addItem(etykieta, kod)
        self._pole_leasing_czesc = QLineEdit()
        self._pole_leasing_czesc.setPlaceholderText("zł z VAT nieodliczonym z tej faktury")
        self._pole_leasing_czesc.setToolTip(
            "zł z VAT nieodliczonym z tej faktury: spłata wartości samochodu (leasing) albo cała opłata (najem)"
        )
        self._checkbox_leasing.toggled.connect(self._leasing_zmienione)
        self._leasing_zmienione(False)

        # Samochód osobowy bez leasingu: składka (pkt 47) albo koszt używania (pkt 46a, 46). Program nie zgaduje
        # użytku ani wartości do ubezpieczenia, więc oba podaje człowiek.
        self._combo_samochod = QComboBox()
        self._combo_samochod.addItem("— brak —", None)
        for kod, etykieta in (
            ("ubezpieczenie", "składka na ubezpieczenie samochodu (pkt 47)"),
            ("uzywanie_mieszane", "koszt używania, samochód także do celów prywatnych (pkt 46a)"),
            ("poza_majatkiem", "samochód spoza majątku firmy, koszty w 20 % (pkt 46)"),
            ("bez_limitu", "zakup, którego limit nie dotyczy (np. nie samochód osobowy)"),
        ):
            self._combo_samochod.addItem(etykieta, kod)
        self._pole_samochod_wartosc = QLineEdit()
        self._pole_samochod_wartosc.setPlaceholderText("tylko przy składce: wartość samochodu do ubezpieczenia w zł")

        # Najdłuższa pozycja ma ~170 znaków: bez tego ustawienia szerokość listy rośnie do długości zdania.
        self._combo_przyczyna = QComboBox()
        self._combo_przyczyna.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._combo_przyczyna.setMinimumContentsLength(40)
        for kod_przyczyny, etykieta in _PRZYCZYNY_KOREKTY:
            self._combo_przyczyna.addItem(etykieta, kod_przyczyny)

        # Podpowiedź reguły księgowania (migracja 0061): reguła WSTAWIA
        # swoje wartości do pól zamiast domyślników, ale decyzja zostaje
        # przy użytkowniku — każde pole da się zmienić przed księgowaniem,
        # a reguła nigdy nie księguje sama.
        if regula is not None:
            indeks_kolumny = self._combo_kolumna.findData(regula.kolumna_kosztu)
            if indeks_kolumny >= 0:
                self._combo_kolumna.setCurrentIndex(indeks_kolumny)
            indeks_odliczenia = self._combo_odliczenie.findData(regula.prawo_do_odliczenia)
            if indeks_odliczenia >= 0:
                self._combo_odliczenie.setCurrentIndex(indeks_odliczenia)
            if regula.proporcja is not None:
                self._pole_proporcja.setText(formatuj_procent(regula.proporcja))
            if regula.podstawa_czesciowego is not None:
                indeks_podstawy = self._combo_podstawa.findData(regula.podstawa_czesciowego)
                if indeks_podstawy >= 0:
                    self._combo_podstawa.setCurrentIndex(indeks_podstawy)
            self._checkbox_srodek_trwaly.setChecked(regula.srodek_trwaly)

        formularz = QFormLayout()
        formularz.addRow("Miesiąc księgi (RRRR-MM):", self._pole_miesiac)
        formularz.addRow("Kolumna kosztu:", self._combo_kolumna)
        formularz.addRow("Prawo do odliczenia VAT:", self._combo_odliczenie)
        formularz.addRow("Proporcja odliczenia:", self._pole_proporcja)
        formularz.addRow("Źródło proporcji:", self._combo_podstawa)
        formularz.addRow("", self._checkbox_srodek_trwaly)
        formularz.addRow("", self._checkbox_oryginal_spoza)
        formularz.addRow("", self._checkbox_leasing)
        formularz.addRow("Wartość samochodu:", self._pole_leasing_wartosc)
        formularz.addRow("Kategoria samochodu:", self._combo_leasing_kategoria)
        formularz.addRow("Część opłaty objęta limitem:", self._pole_leasing_czesc)
        formularz.addRow("Samochód osobowy (bez leasingu):", self._combo_samochod)
        formularz.addRow("Wartość samochodu do ubezpieczenia:", self._pole_samochod_wartosc)
        formularz.addRow("Przyczyna korekty (KSeF):", self._combo_przyczyna)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zaksieguj = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zaksieguj.setText("Zaksięguj")
        przycisk_zaksieguj.setProperty("rola", "glowny")
        self._przycisk_zaksieguj = przycisk_zaksieguj
        self._combo_odliczenie.currentIndexChanged.connect(self._odliczenie_zmienione)
        self._combo_kolumna.currentIndexChanged.connect(self._odliczenie_zmienione)
        self._combo_podstawa.currentIndexChanged.connect(self._odliczenie_zmienione)
        self._odliczenie_zmienione(0)
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        # Pola w przewijaniu, przyciski zawsze na dole (wzór kreatora faktury). Okno startuje w 900 x 700 px,
        # więc mieści się na ekranie 1180 x 820 px, a dłuższa treść przewija się w pionie.
        wnetrze = QWidget()
        uklad_wnetrza = QVBoxLayout(wnetrze)
        uklad_wnetrza.setContentsMargins(0, 0, 0, 0)
        uklad_wnetrza.addWidget(
            napis_zawijany(
                f"Sprzedawca: {wiersz.sprzedawca_nazwa or '(brak)'} — "
                f"brutto {formatuj_kwote(wiersz.brutto)} zł"
            )
        )
        uklad_wnetrza.addLayout(formularz)
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        # `Ignored` w pionie: wysokość treści nie ma ciągnąć za sobą wysokości dialogu.
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        przewijanie.setWidget(wnetrze)

        uklad = QVBoxLayout(self)
        uklad.addWidget(przewijanie)
        uklad.addWidget(przyciski)
        self.resize(900, 700)

    def _odliczenie_zmienione(self, indeks: int) -> None:
        self._pole_proporcja.setEnabled(self._combo_odliczenie.currentData() == "czesciowe")
        self._combo_podstawa.setEnabled(self._combo_odliczenie.currentData() == "czesciowe")
        self._przycisk_zaksieguj.setEnabled(
            self._combo_odliczenie.currentData() != _BEZ_WYBORU_ODLICZENIA
            and self._combo_kolumna.currentData() != _BEZ_WYBORU_KOLUMNA
            and (self._combo_odliczenie.currentData() != "czesciowe" or bool(self._combo_podstawa.currentData()))
        )

    def _leasing_zmienione(self, zaznaczone: bool) -> None:
        for pole in (self._pole_leasing_wartosc, self._combo_leasing_kategoria, self._pole_leasing_czesc):
            pole.setEnabled(zaznaczone)

    def miesiac(self) -> str:
        return self._pole_miesiac.text().strip()

    def kolumna_kosztu(self) -> str:
        return self._combo_kolumna.currentData()

    def odliczenie(self) -> str:
        return self._combo_odliczenie.currentData()

    def przyczyna_korekty(self) -> str | None:
        return self._combo_przyczyna.currentData()

    def podstawa_czesciowego(self) -> str | None:
        """Źródło proporcji przy `czesciowe`, inaczej `None`. Pusty wybór też `None`: usługa odmawia."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return self._combo_podstawa.currentData() or None

    def proporcja(self):
        """`None`, gdy prawo do odliczenia nie jest 'czesciowe' — inaczej
        `Decimal` gotowy z `core.kwoty.parsuj_proporcje_ulamek` (ułamek 0-1).
        Rzuca `NieprawidloweDaneError` (komunikat już pisany pod
        użytkownika w `core.kwoty`) na nieparsowalny tekst — wołający
        (ekran) łapie ten wyjątek i pokazuje go w oknie ostrzeżenia,
        zamiast wysyłać niepoprawną wartość na wątek roboczy."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return parsuj_proporcje_ulamek(self._pole_proporcja.text())

    def srodek_trwaly(self) -> bool:
        return self._checkbox_srodek_trwaly.isChecked()

    def oryginal_spoza_programu(self) -> bool:
        return self._checkbox_oryginal_spoza.isChecked()

    def leasing_samochodu(self):
        """Wartość samochodu, kategoria i część objęta limitem z art. 23 ust. 1 pkt 47a, gdy
        zaznaczono opłatę za samochód; w przeciwnym razie trzy `None`. Kwoty parsuje
        `core.kwoty.parsuj_kwote` (`Decimal`), a na błędny tekst rzuca `NieprawidloweDaneError`."""
        if not self._checkbox_leasing.isChecked():
            return None, None, None
        return (
            parsuj_kwote(self._pole_leasing_wartosc.text()),
            self._combo_leasing_kategoria.currentData(),
            parsuj_kwote(self._pole_leasing_czesc.text()),
        )

    def samochod_zakupu(self):
        """Rodzaj zakupu samochodu i wartość do ubezpieczenia z pól okna (patrz `_samochod_z_pol`)."""
        return _samochod_z_pol(self._combo_samochod, self._pole_samochod_wartosc)


class RegulaZakupuDialog(QDialog):
    """Ręczne zapisanie reguły księgowania zakupu dla NIP sprzedawcy
    (migracja 0061) — ta sama treść, którą program proponuje sam po N
    jednakowych decyzjach, tu wpisana z ręki. Przycisk „Zapisz" jest
    wyłączony, dopóki NIP nie ma dziesięciu cyfr; resztę waliduje
    `kpir.reguly.wstaw_regule` przed zapisem (odliczenie częściowe bez
    proporcji jest odmawiane w usłudze, komunikat wraca przez
    `router_bledow`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nowa reguła księgowania zakupu")

        etykieta_nip = QLabel("NIP sprzedawcy (10 cyfr):")
        self._pole_nip = QLineEdit()
        self._pole_nip.setInputMask("0000000000")
        self._pole_nip.setPlaceholderText("np. 1234567890")

        self._combo_kolumna = QComboBox()
        self._combo_kolumna.addItem("— wybierz —", _BEZ_WYBORU_KOLUMNA)
        for kod, etykieta in _KOLUMNY_KOSZTU:
            self._combo_kolumna.addItem(etykieta, kod)

        self._combo_odliczenie = QComboBox()
        self._combo_odliczenie.addItem("— wybierz —", _BEZ_WYBORU_ODLICZENIA)
        for kod, etykieta in _ODLICZENIA:
            self._combo_odliczenie.addItem(etykieta, kod)

        self._pole_proporcja = QLineEdit()
        self._pole_proporcja.setPlaceholderText("np. 0,5 albo 50% — tylko dla odliczenia częściowego")
        self._pole_proporcja.setEnabled(False)
        self._combo_podstawa = QComboBox()
        self._combo_podstawa.addItem("— wybierz źródło —", "")
        for kod, etykieta in _ZRODLA_PROPORCJI:
            self._combo_podstawa.addItem(etykieta, kod)
        self._combo_podstawa.setEnabled(False)
        self._combo_odliczenie.currentIndexChanged.connect(self._odliczenie_zmienione)
        self._combo_kolumna.currentIndexChanged.connect(self._odliczenie_zmienione)
        self._combo_podstawa.currentIndexChanged.connect(self._kompletnosc)
        self._combo_odliczenie.currentIndexChanged.connect(self._kompletnosc)
        self._combo_kolumna.currentIndexChanged.connect(self._kompletnosc)

        self._checkbox_srodek_trwaly = QCheckBox("Reguła podpowiada środek trwały")

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zapisz = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zapisz.setText("Zapisz regułę")
        przycisk_zapisz.setProperty("rola", "glowny")
        przycisk_zapisz.setEnabled(False)
        self._przycisk_zapisz = przycisk_zapisz
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        formularz = QFormLayout()
        formularz.addRow(etykieta_nip, self._pole_nip)
        formularz.addRow("Kolumna kosztu:", self._combo_kolumna)
        formularz.addRow("Prawo do odliczenia VAT:", self._combo_odliczenie)
        formularz.addRow("Proporcja odliczenia:", self._pole_proporcja)
        formularz.addRow("Źródło proporcji:", self._combo_podstawa)
        formularz.addRow("", self._checkbox_srodek_trwaly)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Reguła PODPOWIEDZA te wartości przy księgowaniu faktur tego\n"
                "sprzedawcy i nigdy nie księguje sama — wpis powstaje tylko\n"
                "z decyzji użytkownika."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

        self._pole_nip.textChanged.connect(self._kompletnosc)
        self._kompletnosc()

    def _odliczenie_zmienione(self, _indeks: int) -> None:
        czesciowe = self._combo_odliczenie.currentData() == "czesciowe"
        self._pole_proporcja.setEnabled(czesciowe)
        self._combo_podstawa.setEnabled(czesciowe)

    def _kompletnosc(self, *_a: object) -> None:
        nip = self._pole_nip.text().replace(" ", "")
        self._przycisk_zapisz.setEnabled(
            nip.isdigit()
            and len(nip) == 10
            and self._combo_kolumna.currentData() != _BEZ_WYBORU_KOLUMNA
            and self._combo_odliczenie.currentData() != _BEZ_WYBORU_ODLICZENIA
            and (self._combo_odliczenie.currentData() != "czesciowe" or bool(self._combo_podstawa.currentData()))
        )

    def sprzedawca_nip(self) -> str:
        return self._pole_nip.text().replace(" ", "")

    def kolumna_kosztu(self) -> str:
        return str(self._combo_kolumna.currentData())

    def odliczenie(self) -> str:
        return str(self._combo_odliczenie.currentData())

    def podstawa_czesciowego(self) -> str | None:
        """Źródło proporcji przy `czesciowe`, inaczej `None`. Pusty wybór to `None`: usługa odmawia zapisu."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return self._combo_podstawa.currentData() or None

    def proporcja(self):
        """`None`, gdy prawo do odliczenia nie jest 'czesciowe' — inaczej
        `Decimal` z `core.kwoty.parsuj_proporcje_ulamek` (ułamek 0-1). Rzuca
        `NieprawidloweDaneError` na nieparsowalny tekst — wołający
        (ekran) łapie go i pokazuje w oknie ostrzeżenia."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return parsuj_proporcje_ulamek(self._pole_proporcja.text())

    def srodek_trwaly(self) -> bool:
        return self._checkbox_srodek_trwaly.isChecked()


class PotwierdzenieDosylkiDialog(OknoPotwierdzenia):
    """Potwierdzenie dosyłki wszystkich faktur offline do KSeF. Środowisko
    przychodzi od wołającego, czyli z ustawień okna, tak samo jak przy
    pobraniu i wystawieniu. Wysyłka jest nieodwracalna, więc dialog mówi to wprost."""

    def __init__(self, srodowisko: str, parent: QWidget | None = None) -> None:
        skutki = (
            f"Środowisko: {srodowisko.upper()}\n"
            "Wszystkie faktury offline, które czekają na dosyłkę, pójdą do KSeF.\n"
            "Numer KSeF trafi do kolumny 3 KPiR, a dowód do dziennika zdarzeń."
        )
        if srodowisko == "test":
            skutki += "\nŚrodowisko testowe KSeF: wysyłka nie trafia do produkcyjnego systemu."
        else:
            skutki += "\nŚrodowisko produkcyjne: faktury trafią do KSeF nieodwracalnie."
        super().__init__(
            parent,
            "Doślij faktury offline do KSeF",
            skutki=skutki,
            napis_potwierdzenia="Doślij do KSeF",
        )


class PotwierdzeniePonowieniaDialog(OknoPotwierdzenia):
    """Potwierdzenie ponowienia wysyłki szkicu, którego próba została zamknięta jako nie doszła. Do KSeF idzie
    dokładnie ten sam zapisany XML (bez formularza), w środowisku tej próby. Wysyłka jest nieodwracalna, więc dialog mówi to wprost."""

    def __init__(self, podsumowanie: PodsumowaniePonowienia, parent: QWidget | None = None) -> None:
        """`podsumowanie` to odczyt usługi (`polecenia.podsumowanie_ponowienia`): numer, środowisko próby, data P_1
        i ostrzeżenie o dacie. Dialog nie czyta bazy, tylko pokazuje to, co pobrał adapter przez wątek roboczy."""
        srodowisko = podsumowanie.srodowisko or ""
        numer = podsumowanie.numer
        data = podsumowanie.data_wystawienia.isoformat() if podsumowanie.data_wystawienia else "brak w zapisanej treści"
        skutki = (
            f"Faktura {numer}: do KSeF pójdzie dokładnie ta sama treść XML, która była w przerwanej próbie.\n"
            f"Środowisko próby: {srodowisko.upper()}.\n"
            f"Data wystawienia (P_1) z zapisanej treści: {data}.\n"
            "Numer KSeF trafi do faktury, a dowód do dziennika zdarzeń."
        )
        if podsumowanie.ostrzezenie_daty:
            skutki += f"\nUWAGA: {podsumowanie.ostrzezenie_daty}"
        if srodowisko == "prod":
            skutki += "\nŚrodowisko produkcyjne: faktura trafi do KSeF nieodwracalnie."
        super().__init__(
            parent,
            "Ponowienie wysyłki faktury",
            skutki=skutki,
            napis_potwierdzenia="Ponów wysyłkę",
        )
        # Pole formy pokazuje dialog tylko wtedy, gdy usługa mówi, że ponowienie tej faktury jej wymaga (ZAL w spółce).
        self._zapisana_forma = ""
        self._forma_zaplaty: QComboBox | None = None
        if podsumowanie.forma_zaplaty_wymagana:
            self._forma_zaplaty = QComboBox()
            self._forma_zaplaty.addItems(["", "rachunek", "kasa", "mpp"])
            formularz = QFormLayout()
            formularz.addRow("Forma zapłaty zaliczki (wymagana):", self._forma_zaplaty)
            self.uklad.insertLayout(self.uklad.indexOf(self.banner) + 1, formularz)

    def accept(self) -> None:
        """Bez formy zapłaty przy ZAL w spółce okno nie zleca wysyłki: odmowa zostaje w oknie, nic nie idzie do KSeF."""
        if self._forma_zaplaty is not None and not self._forma_zaplaty.currentText():
            QMessageBox.warning(
                self,
                "Brak formy zapłaty",
                "Faktura ZAL w spółce wymaga formy zapłaty zaliczki: wybierz rachunek, kasę albo mpp. Nic nie wysłano.",
            )
            return
        # Wybór zapisany przed zamknięciem: `exec` usuwa okno, a wołający czyta formę po nim.
        self._zapisana_forma = self._forma_zaplaty.currentText() if self._forma_zaplaty is not None else ""
        super().accept()

    def forma_zaplaty(self) -> str:
        """Forma wybrana w dialogu; pusty napis, gdy pola nie ma (faktura bez formy)."""
        return self._zapisana_forma


class ZamknijSzkicDialog(QDialog):
    """Zamknięcie szkicu po próbie, której nie da się ponowić. Odrzuca fakturę z powodem, więc dialog wymaga
    uzasadnienia i pisemnej frazy z numerem i środowiskiem próby. Przycisk czeka, aż oba pola będą wpisane.
    Odpytanie KSeF i decyzję podejmuje usługa, nie dialog: dialog tylko zbiera i pokazuje skutek."""

    def __init__(self, numer: str, srodowisko: str | None, fraza: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fraza = fraza
        self.setWindowTitle(f"Zamknij szkic: {numer}")
        uklad = QVBoxLayout(self)
        if srodowisko is None:
            # Szkic bez próby wysyłki: nie ma środowiska ani pytania KSeF, bo do KSeF nic nie wyszło.
            skutki = QLabel(
                f"Faktura {numer} nie była wysyłana do KSeF. Zostanie odrzucona z powodem i nie wejdzie do obrotu, "
                "a jej numer nie wróci do puli."
            )
        else:
            skutki = QLabel(
                f"Faktura {numer} zostanie odrzucona z powodem i nie wejdzie do obrotu. Zastępczą wystawia się osobno.\n"
                f"Środowisko próby: {srodowisko.upper()}. Przed zamknięciem program zapyta KSeF o każdą próbę tego szkicu.\n"
                "Gdy KSeF zna fakturę, nie odpowiada albo od próby nie minęło 30 minut, nic nie zostanie zapisane."
            )
        skutki.setWordWrap(True)
        uklad.addWidget(skutki)
        if srodowisko == "prod":
            uklad.addWidget(QLabel("Środowisko produkcyjne: zamknięcie dotyczy produkcyjnego KSeF."))

        formularz = QFormLayout()
        self._pole_uzasadnienie = QLineEdit()
        self._pole_uzasadnienie.setPlaceholderText(
            "dlaczego szkic nie będzie dokończony" if srodowisko is None
            else "co sprawdzono w aplikacji KSeF i dlaczego szkicu nie da się ponowić"
        )
        self._pole_fraza = QLineEdit()
        self._pole_fraza.setPlaceholderText(fraza)
        formularz.addRow("Uzasadnienie:", self._pole_uzasadnienie)
        formularz.addRow("Potwierdzenie:", self._pole_fraza)
        uklad.addLayout(formularz)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zamknij szkic")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

        self._pole_uzasadnienie.textChanged.connect(self._odswiez)
        self._pole_fraza.textChanged.connect(self._odswiez)
        self._odswiez()

    def _odswiez(self, *_argumenty: object) -> None:
        gotowe = bool(self.uzasadnienie()) and self._pole_fraza.text().strip() == self._fraza
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(gotowe)

    def uzasadnienie(self) -> str:
        return self._pole_uzasadnienie.text().strip()


#: Przypadki trybu offline, które okno proponuje (art. 106ne, 106ng, 106nh ustawy o VAT);
#: usługa sprawdza wybór i odmawia zamiast zgadywać.
_PRZYPADKI_OFFLINE_OKNO: tuple[tuple[str, str], ...] = (
    ("awaria", "awaria ogłoszona w Biuletynie Informacji Publicznej (art. 106ne ust. 1)"),
    ("niedostepnosc", "niedostępność KSeF (art. 106nh)"),
    ("komunikat", "komunikat w środkach przekazu, bez dosyłki (art. 106ng)"),
)


class PrzypadekOfflineDialog(QDialog):
    """Przypadek trybu offline i data zakończenia przyczyny zaznaczonej faktury
    offline. Oba pola startują PUSTE: przypadku ani daty program nie zgaduje
    (reguła 5). Odmowę (brak obu, data z przyszłości, data przed wystawieniem)
    daje usługa po zatwierdzeniu, a nie dialog."""

    def __init__(self, numer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Przypadek trybu offline: {numer}")
        uklad = QVBoxLayout(self)
        opis = QLabel(
            "Przypadek i data zakończenia przyczyny z komunikatu MF ustalają termin "
            "dosyłki (art. 106nha ustawy o VAT). Pola nie mają wartości domyślnych."
        )
        opis.setWordWrap(True)
        uklad.addWidget(opis)

        self._combo = QComboBox()
        self._combo.addItem("wybierz", "")
        for kod, etykieta in _PRZYPADKI_OFFLINE_OKNO:
            self._combo.addItem(etykieta, kod)
        self._data = PoleDatyBezWartosciPoczatkowej(self)
        self._poczatek = PoleDatyBezWartosciPoczatkowej(self)
        formularz = QFormLayout()
        formularz.addRow("Przypadek:", self._combo)
        formularz.addRow("Data zakończenia przyczyny:", self._data)
        formularz.addRow("Początek niedostępności (tylko dla niedostępności KSeF):", self._poczatek)
        uklad.addLayout(formularz)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz przypadek")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

    def przypadek(self) -> str | None:
        return self._combo.currentData() or None

    def zakonczono(self) -> date | None:
        return self._data.wartosc()

    def poczatek(self) -> date | None:
        return self._poczatek.wartosc()


class PotwierdzenieZmianySrodowiskaDialog(OknoPotwierdzenia):
    """Potwierdzenie przełączenia środowiska KSeF `test`/`prod` —
    wołane z `gui.screens.ustawienia.EkranUstawienia._srodowisko_zmienione`
    PRZED zapisaniem wyboru do `StanAplikacji` i PRZED śladem w
    dzienniku (`uslugi.ustawienia.zmien_srodowisko_ksef`).

    Konstruktor przyjmuje wprost `stare`/`nowe`, nie gotowe zdanie —
    tekst bannera liczy `ostrzezenie_zmiany_srodowiska` (domena), ten
    dialog go tylko pokazuje."""

    def __init__(self, stare: str, nowe: str, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Zmienić środowisko KSeF na {nowe.upper()}?",
            skutki=ostrzezenie_zmiany_srodowiska(stare, nowe) or "",
            napis_potwierdzenia="Zmień środowisko",
        )


class PominFaktureZakupuDialog(QDialog):
    """Powód decyzji „nie księguję tej faktury" PRZED wywołaniem
    `polecenia.pomin_fakture_zakupu` (migracja 0039).

    Pusty powód NIE POZWALA zatwierdzić — przycisk „Zapisz decyzję" jest
    wyłączony, dopóki pole nie ma niepustej treści. To ta sama reguła co
    `required=True` przy `ksef pomin --powod` w wierszu poleceń i ten sam
    `CHECK (trim(powod) <> '')` w bazie; okno nie łagodzi jej po swojemu
    (reguła 5). Sprawdzenie w oknie nie ZASTĘPUJE tamtych dwóch — jest
    trzecim, najwcześniejszym, żeby właściciel dowiedział się o braku
    przed kliknięciem, a nie z komunikatu błędu po nim."""

    def __init__(self, wiersz: WierszFakturyZakupu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nie księguję tej faktury")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                f"Faktura {wiersz.numer_faktury} od "
                f"{wiersz.sprzedawca_nazwa or wiersz.sprzedawca_nip or 'nieznany'}\n"
                f"na {formatuj_kwote(wiersz.brutto)} zł brutto."
            )
        )
        uklad.addWidget(
            QLabel(
                "Faktura ZOSTANIE w bazie jako pobrana i dalej istnieje w KSeF.\n"
                "Przestanie blokować zamknięcie miesiąca i wysyłkę deklaracji.\n"
                "Powód trafia do dziennika zdarzeń i do eksportu audytowego —\n"
                "to jest odpowiedź na pytanie urzędu, jeśli kiedyś padnie."
            )
        )

        formularz = QFormLayout()
        self._pole_powod = QLineEdit()
        self._pole_powod.setPlaceholderText("np. wydatek prywatny, faktura do korekty")
        formularz.addRow("Powód:", self._pole_powod)
        uklad.addLayout(formularz)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Zapisz decyzję"
        )
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

        self._pole_powod.textChanged.connect(self._powod_zmieniony)
        self._powod_zmieniony("")

    def _powod_zmieniony(self, _tekst: str) -> None:
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self.powod())
        )

    def powod(self) -> str:
        return self._pole_powod.text().strip()


class UzupelnijKursZakupuDialog(QDialog):
    """Zbiera tryb uzupełnienia kursu faktury zakupu w walucie bez kursu NBP PRZED wywołaniem
    `polecenia.uzupelnij_kurs_zakupu`. Tryb NBP pobiera kurs w tle, wpis ręczny wymaga kursu i tabeli
    z tabeli NBP. Nic nie jest wypełniane za użytkownika.

    Tryb poprawy ("Popraw kurs") pokazuje się, gdy kurs PIT jest zapisany, a nic innego nie brakuje: wtedy
    wyłącznie wpis ręczny, kurs PIT i tabela są wymagane, kurs VAT opcjonalny."""

    def __init__(self, wiersz: WierszFakturyZakupu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._poprawa = wiersz.kurs_do_poprawy and not wiersz.potrzebuje_kursu
        self.setWindowTitle("Popraw kurs" if self._poprawa else "Uzupełnij kurs")
        uklad = QVBoxLayout(self)
        if self._poprawa:
            opis = (
                f"Faktura {wiersz.numer_faktury} ma zapisany kurs NBP {wiersz.kurs_nbp}. Wpisz poprawny kurs i tabelę "
                "z tabel NBP. Poprawka działa, dopóki faktura nie wejdzie do księgi ani do rejestru VAT."
            )
        elif wiersz.kurs_nbp is None:
            opis = f"Faktura {wiersz.numer_faktury} jest w walucie {wiersz.waluta} i nie ma kursu NBP.\n" \
                "Bez kursu faktura nie wejdzie do KPiR."
        else:
            opis = (
                f"Faktura {wiersz.numer_faktury} w walucie {wiersz.waluta} ma kurs NBP, ale brakuje kursu VAT z "
                "innego dnia (art. 31a ustawy o VAT). Pobierz go z NBP; kursu PIT program nie nadpisuje."
            )
        uklad.addWidget(QLabel(opis))
        self._nbp = QRadioButton("Pobierz kurs z NBP (ostatni dzień roboczy przed wystawieniem)")
        self._reczny = QRadioButton("Wpisz kurs i tabelę z tabel NBP")
        self._nbp.setChecked(True)
        if self._poprawa:
            self._reczny.setChecked(True)
        else:
            uklad.addWidget(self._nbp)
            uklad.addWidget(self._reczny)
        # Kurs PIT jest już w fakturze, gdy brakuje tylko kursu VAT: wtedy ręcznie wpisuje się tylko VAT.
        # Ręczny PIT wpisuje się, gdy go brakuje, albo gdy zapisany kurs wymaga poprawy (także przy brakującym VAT).
        self._pit_brak = wiersz.kurs_nbp is None
        self._pit_do_wpisu = self._pit_brak or wiersz.kurs_do_poprawy

        formularz = QFormLayout()
        self._pole_kurs = QLineEdit()
        self._pole_kurs.setPlaceholderText("kurs, np. 4,3100")
        self._pole_tabela = QLineEdit()
        self._pole_tabela.setPlaceholderText("tabela, np. 173/A/NBP/2026")
        self._pole_kurs_vat = QLineEdit()
        self._pole_kurs_vat.setPlaceholderText("kurs VAT, np. 4,3000 (gdy waluty nie ma w tabeli A)")
        self._pole_tabela_vat = QLineEdit()
        self._pole_tabela_vat.setPlaceholderText("tabela VAT, np. 173/B/NBP/2026")
        formularz.addRow("Kurs PIT:", self._pole_kurs)
        formularz.addRow("Tabela PIT:", self._pole_tabela)
        formularz.addRow("Kurs VAT:", self._pole_kurs_vat)
        formularz.addRow("Tabela VAT:", self._pole_tabela_vat)
        uklad.addLayout(formularz)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Popraw" if self._poprawa else "Uzupełnij")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

        self._nbp.toggled.connect(self._odswiez)
        self._pole_kurs.textChanged.connect(self._odswiez)
        self._pole_tabela.textChanged.connect(self._odswiez)
        self._pole_kurs_vat.textChanged.connect(self._odswiez)
        self._pole_tabela_vat.textChanged.connect(self._odswiez)
        self._odswiez()

    def _odswiez(self, *_argumenty: object) -> None:
        reczny = self._poprawa or self._reczny.isChecked()
        pit = reczny and self._pit_do_wpisu
        self._pole_kurs.setEnabled(pit)
        self._pole_tabela.setEnabled(pit)
        self._pole_kurs_vat.setEnabled(reczny)
        self._pole_tabela_vat.setEnabled(reczny)
        # Brak kursu PIT: ręczny wpis musi go podać. Zapisany PIT można poprawić kursem i tabelą albo samym VAT-em.
        pit_pelny = bool(self.kurs() and self.tabela())
        vat_pelny = bool(self.kurs_vat() and self.tabela_vat())
        gotowe_reczny = pit_pelny if self._pit_brak else (pit_pelny or vat_pelny)
        gotowe = (not self._poprawa and self.z_nbp()) or (reczny and gotowe_reczny)
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(gotowe)

    def z_nbp(self) -> bool:
        return not self._poprawa and self._nbp.isChecked()

    def kurs(self) -> str:
        return self._pole_kurs.text().strip() if self._pit_do_wpisu else ""

    def tabela(self) -> str:
        return self._pole_tabela.text().strip() if self._pit_do_wpisu else ""

    def kurs_vat(self) -> str:
        return self._pole_kurs_vat.text().strip()

    def tabela_vat(self) -> str:
        return self._pole_tabela_vat.text().strip()


class ParametryZakupuZagranicznego(TypedDict):
    """Argumenty `polecenia.dodaj_zakup_zagraniczny` z formularza (poza
    `cfg`, `conn`, `kontekst` i `kolumna_kosztu`), z typami tej funkcji."""

    numer_faktury: str
    nazwa_dostawcy: str
    kraj_dostawcy: str
    nr_vat_dostawcy: str
    adres_dostawcy: str | None
    data_wystawienia: str
    data_wykonania: str
    data_zaplaty: str
    waluta: str
    kwota_netto: str
    kwota_vat: str | None
    kurs_nbp: str | None
    tabela_nbp: str | None
    kurs_vat: str | None
    tabela_vat: str | None
    usluga_zwolniona: bool | None
    vat_do_kosztow: bool | None
    odliczenie: str | None
    proporcja_szacunkowa: str | None
    opis: str | None
    towar_art17: bool
    stawka_vat: str | None
    oswiadczenie_art17: bool | None
    zaplata_calosc: bool | None
    potwierdzam_art_28b: bool
    samochod_rodzaj: str | None
    samochod_wartosc_ubezpieczenia: Decimal | None


def _odliczenia_importu(dzis: date) -> tuple[tuple[str, str], ...]:
    """Prawo do odliczenia z importu usług (`uslugi.prawo_odliczenia`): kod i etykieta.
    Udział pojazdu mieszanego z rejestru na dzień."""
    udzial = rejestr_regul.procent_tekst(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, dzis)
    return (
        ("pelne", "pełne"),
        ("pojazd-50", f"pojazd {udzial} % (art. 86a)"),
        ("proporcja-art90", "proporcja z art. 90"),
        ("brak", "brak prawa (art. 88)"),
    )


def _combo_odliczenia_importu() -> QComboBox:
    """Lista bez domyślnego wyboru: pusta pozycja to brak odpowiedzi, a usługa odmówi przy VAT."""
    combo = QComboBox()
    combo.addItem("— wybierz —", None)
    for kod, etykieta in _odliczenia_importu(date.today()):
        combo.addItem(etykieta, kod)
    return combo


def _lista_wyboru(pozycje: list[tuple[str, str]]) -> QComboBox:
    """Lista z pozycją pustą pierwszą: start bez wyboru, nie domyślna wartość."""
    combo = QComboBox()
    for wartosc, etykieta in pozycje:
        combo.addItem(etykieta, wartosc)
    return combo


class DokumentWewnetrznyDialog(QDialog):
    """Zbiera dane dokumentu wewnętrznego VAT (nieodpłatne przekazanie, użycie albo
    usługa, art. 7 ust. 2 i art. 8 ust. 2 ustawy o VAT) PRZED wywołaniem
    `polecenia.zapisz_dokument_wewnetrzny`, czyli tej samej funkcji co CLI i strona
    (reguła 4).

    Żadne pole nie ma wartości domyślnej: pusty wybór idzie do usługi jako pusty
    napis, a usługa odmawia (reguła 5). Kwoty idą jako napisy; parsuje je `core.kwoty`."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dokument wewnętrzny (VAT bez faktury)")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Nieodpłatne przekazanie albo użycie, które rodzi VAT należny bez faktury\n"
                "(art. 7 ust. 2 i art. 8 ust. 2 ustawy o VAT). Dokument dostaje numer WEW."
            )
        )
        formularz = QFormLayout()
        self._rodzaj = _lista_wyboru(
            [
                ("", "— wybierz —"),
                ("przekazanie", "Towar przekazany na cele osobiste (art. 7 ust. 2)"),
                ("prezent", "Prezent o małej wartości na cele działalności (art. 7 ust. 3 i 4)"),
                ("uzycie", "Towar z firmy użyty na cele inne niż działalność (art. 8 ust. 2 pkt 1)"),
                ("usluga", "Nieodpłatna usługa (art. 8 ust. 2 pkt 2)"),
            ]
        )
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD: przekazania, użycia albo świadczenia")
        self._odbiorca = QLineEdit()
        self._odbiorca.setPlaceholderText("kto dostał nieodpłatnie")
        self._wartosc = QLineEdit()
        self._wartosc.setPlaceholderText("cena nabycia albo koszt bez VAT, w zł (cała pozycja)")
        self._stawka = _lista_wyboru(_wybor_stawek_vat(date.today()))
        self._ilosc = QLineEdit()
        self._ilosc.setPlaceholderText("tylko prezent: liczba sztuk")
        self._odliczenie = _lista_wyboru(
            [
                ("", "— wybierz —"),
                ("tak", "Tak"),
                ("nie", "Nie"),
                ("czesciowe", "Częściowe (VAT od całej ceny, art. 7 ust. 2)"),
            ]
        )
        self._ewidencja = _lista_wyboru([("", "— wybierz —"), ("tak", "Tak"), ("nie", "Nie")])
        formularz.addRow("Rodzaj zdarzenia", self._rodzaj)
        formularz.addRow("Data zdarzenia", self._data)
        formularz.addRow("Kto dostał nieodpłatnie", self._odbiorca)
        formularz.addRow("Wartość bez VAT", self._wartosc)
        formularz.addRow("Stawka VAT", self._stawka)
        formularz.addRow("Liczba sztuk", self._ilosc)
        formularz.addRow("Prawo do odliczenia VAT z nabycia", self._odliczenie)
        formularz.addRow("Ewidencja prezentów (tylko prezent)", self._ewidencja)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz dokument")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_dokument_wewnetrzny`."""
        return {
            "rodzaj": self._rodzaj.currentData(),
            "data_zdarzenia": self._data.text().strip(),
            "nazwa_odbiorcy": self._odbiorca.text(),
            "wartosc": self._wartosc.text(),
            "stawka": self._stawka.currentData(),
            "ilosc": self._ilosc.text().strip(),
            "odliczenie": self._odliczenie.currentData(),
            "ewidencja": self._ewidencja.currentData(),
        }


class PrzemieszczenieDialog(QDialog):
    """Zbiera dane przemieszczenia własnego towaru bez faktury (WDT z art. 13 ust. 3, WNT z art. 11
    ust. 1, wyłączenie z art. 13 ust. 4) PRZED wywołaniem `polecenia.zapisz_przemieszczenie`, czyli tej
    samej funkcji co CLI i strona (reguła 4). Żadne pole nie ma wartości domyślnej (reguła 5)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Przemieszczenie towaru (VAT bez faktury)")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Wysyłka do innego państwa UE (WDT, art. 13 ust. 3), powrót (WNT, art. 11 ust. 1) "
                "albo przemieszczenie bez WDT (art. 13 ust. 4). Dokument dostaje numer WEW."
            )
        )
        formularz = QFormLayout()
        self._rodzaj = _lista_wyboru(
            [
                ("", "— wybierz —"),
                ("wdt", "Wysyłka do innego państwa UE (WDT, art. 13 ust. 3)"),
                ("wnt", "Powrót z innego państwa UE (WNT, art. 11 ust. 1)"),
                ("wylaczenie", "Przemieszczenie bez WDT, np. do naprawy (art. 13 ust. 4)"),
            ]
        )
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD: dzień przemieszczenia")
        self._kraj = QLineEdit()
        self._kraj.setPlaceholderText("kod ISO państwa UE, np. DE")
        self._nr_vat_ue = QLineEdit()
        self._nr_vat_ue.setPlaceholderText("numer VAT UE podatnika w tym państwie (WDT, WNT)")
        self._wartosc = QLineEdit()
        self._wartosc.setPlaceholderText("cena nabycia albo koszt wytworzenia bez VAT, w zł")
        self._stawka = _lista_wyboru(
            [("", "— wybierz —"), ("23", "23%"), ("8", "8%"), ("5", "5%")]
        )
        self._odliczenie = _lista_wyboru(
            [("", "— wybierz —"), ("tak", "Tak"), ("nie", "Nie"), ("czesciowe", "Częściowe (proporcja)")]
        )
        self._proporcja = QLineEdit()
        self._proporcja.setPlaceholderText("tylko WNT z częściowym prawem: ułamek 0,6 albo 60%")
        self._punkt = _lista_wyboru([("", "— wybierz —"), *OPISY_PUNKTOW_WYLACZEN])
        self._data_powrotu = QLineEdit()
        self._data_powrotu.setPlaceholderText("RRRR-MM-DD: tylko wyłączenie, dzień powrotu")
        self._opis = QLineEdit()
        self._opis.setPlaceholderText("tylko wyłączenie: co to za towar, np. maszyna do naprawy")
        self._ilosc = QLineEdit()
        self._ilosc.setPlaceholderText("tylko wyłączenie: np. 2 szt.")
        formularz.addRow("Rodzaj przemieszczenia", self._rodzaj)
        formularz.addRow("Dzień przemieszczenia", self._data)
        formularz.addRow("Kraj UE", self._kraj)
        formularz.addRow("Numer VAT UE w tym państwie", self._nr_vat_ue)
        formularz.addRow("Wartość bez VAT", self._wartosc)
        formularz.addRow("Stawka krajowa (tylko WNT)", self._stawka)
        formularz.addRow("Prawo do odliczenia (tylko WNT)", self._odliczenie)
        formularz.addRow("Proporcja art. 90 (tylko WNT częściowe)", self._proporcja)
        formularz.addRow("Punkt art. 13 ust. 4 (tylko wyłączenie)", self._punkt)
        formularz.addRow("Data powrotu (tylko wyłączenie)", self._data_powrotu)
        formularz.addRow("Opis towaru (wyłączenie, wymagany)", self._opis)
        formularz.addRow("Ilość towaru (wyłączenie, wymagana)", self._ilosc)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz przemieszczenie")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_przemieszczenie`."""
        return {
            "rodzaj": self._rodzaj.currentData(),
            "data": self._data.text().strip(),
            "kraj": self._kraj.text().strip(),
            "nr_vat_ue": self._nr_vat_ue.text().strip(),
            "wartosc": self._wartosc.text(),
            "stawka": self._stawka.currentData(),
            "odliczenie": self._odliczenie.currentData(),
            "proporcja": self._proporcja.text().strip(),
            "punkt": self._punkt.currentData(),
            "data_powrotu": self._data_powrotu.text().strip(),
            "opis": self._opis.text().strip(),
            "ilosc": self._ilosc.text().strip(),
        }


class PrzemieszczenieDowodDialog(QDialog):
    """Dowód wywozu WDT z przemieszczenia PRZED wywołaniem `polecenia.zapisz_dowod_przemieszczenia`: ta sama funkcja
    co CLI i strona (reguła 4). Żadne pole nie ma wartości domyślnej (reguła 5)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dowód wywozu przemieszczenia")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Dowód wywozu WDT z przemieszczenia (art. 42 ust. 14 ustawy o VAT). Przed terminem deklaracji daje "
                "0 %, po terminie program wykazuje go korektą."
            )
        )
        formularz = QFormLayout()
        self._numer = QLineEdit()
        self._numer.setPlaceholderText("numer WEW/RRRR/NNNN z komunikatu przemieszczenia")
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD: dzień, w którym dowód przyszedł")
        self._dokument = QLineEdit()
        self._dokument.setPlaceholderText("np. numer CMR, MRN, potwierdzenie wywozu")
        formularz.addRow("Numer przemieszczenia", self._numer)
        formularz.addRow("Dzień otrzymania dowodu", self._data)
        formularz.addRow("Opis dowodu", self._dokument)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz dowód")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_dowod_przemieszczenia`."""
        return {
            "numer": self._numer.text().strip(),
            "data_otrzymania": self._data.text().strip(),
            "dokument": self._dokument.text(),
        }


class PrzemieszczenieStawkaDialog(QDialog):
    """Stawka krajowa WDT z przemieszczenia bez dowodu PRZED wywołaniem `polecenia.zapisz_stawke_przemieszczenia`:
    ta sama funkcja co CLI i strona (reguła 4). Stawki nie ma wartości domyślnej (reguła 5)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stawka krajowa przemieszczenia")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Stawka krajowa dla WDT z przemieszczenia, gdy dowodu wywozu nie ma (art. 42 ust. 12 ustawy o VAT). "
                "Stawkę wpisuje się przy dokumencie, program jej nie zgaduje."
            )
        )
        formularz = QFormLayout()
        self._numer = QLineEdit()
        self._numer.setPlaceholderText("numer WEW/RRRR/NNNN z komunikatu przemieszczenia")
        self._stawka = _lista_wyboru([("", "— wybierz —"), ("23", "23%"), ("8", "8%"), ("5", "5%")])
        formularz.addRow("Numer przemieszczenia", self._numer)
        formularz.addRow("Stawka krajowa", self._stawka)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz stawkę")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_stawke_przemieszczenia`."""
        return {"numer": self._numer.text().strip(), "stawka_vat": self._stawka.currentData()}


class CallOffZdarzenieDialog(QDialog):
    """Zdarzenie wysyłki call-off PRZED wywołaniem tej samej funkcji co CLI i strona (reguła 4):
    przejęcie (art. 13i), powrót towaru (art. 13l ust. 2), ustanie warunków przed terminem (art. 13k) albo
    rozliczenie po terminie (art. 13l ust. 1). Żadne pole nie ma wartości domyślnej (reguła 5)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zdarzenie wysyłki call-off")
        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Numer wysyłki podaje lista otwartych wysyłek. Przejęcie, powrót i ustanie mogą dotyczyć "
                "części wartości; reszta wysyłki zostaje otwarta."
            )
        )
        formularz = QFormLayout()
        self._rodzaj = QComboBox()
        self._rodzaj.addItem("— wybierz —", "")
        self._rodzaj.addItem("Przejęcie towaru przez nabywcę (art. 13i)", "przejecie")
        self._rodzaj.addItem("Powrót towaru do Polski, w ewidencji (art. 13l ust. 2)", "powrot")
        self._rodzaj.addItem("Ustanie warunków przed terminem (art. 13k)", "ustanie")
        self._rodzaj.addItem("Rozliczenie po terminie bez przejęcia (art. 13l ust. 1)", "rozlicz")
        formularz.addRow("Zdarzenie", self._rodzaj)
        self._id = QLineEdit()
        formularz.addRow("Numer wysyłki", self._id)
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD")
        formularz.addRow("Dzień zdarzenia", self._data)
        self._wartosc = QLineEdit()
        self._wartosc.setPlaceholderText("puste: cała pozostała wartość")
        formularz.addRow("Część wartości w zł (przejęcie, powrót, ustanie)", self._wartosc)
        self._powod = QComboBox()
        self._powod.addItem("— wybierz —", "")
        self._powod.addItem("zbycie innemu podmiotowi (art. 13k ust. 2)", "zbycie")
        self._powod.addItem("dalsza wysyłka (art. 13k ust. 3)", "dalsza-wysylka")
        self._powod.addItem("utrata, kradzież albo zniszczenie (art. 13k ust. 4)", "utrata")
        formularz.addRow("Powód ustania (tylko ustanie)", self._powod)
        self._nr_vat_wlasny = QLineEdit()
        self._nr_vat_wlasny.setPlaceholderText("puste, gdy wysyłka ma już numer")
        formularz.addRow("Numer VAT UE własny w kraju magazynu (ustanie, rozliczenie)", self._nr_vat_wlasny)
        uklad.addLayout(formularz)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz zdarzenie")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza: wybór rodzaju zdarzenia i pola w kształcie argumentów poleceń wysyłki."""
        return {
            "rodzaj": self._rodzaj.currentData(),
            "id": self._id.text().strip(),
            "data": self._data.text().strip(),
            "wartosc": self._wartosc.text().strip(),
            "powod": self._powod.currentData(),
            "nr_vat_wlasny": self._nr_vat_wlasny.text().strip(),
        }


class CallOffDialog(QDialog):
    """Zbiera dane wysyłki do magazynu call-off z Polski (art. 13h) PRZED wywołaniem
    `polecenia.zapisz_call_off`, czyli tej samej funkcji co CLI i strona (reguła 4)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Magazyn call-off wysłany z Polski")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Wysyłka do magazynu w innym państwie UE. Termin przejęcia to 12 miesięcy od "
                "wprowadzenia do magazynu (art. 13i). Wysyłka dostaje numer ewidencji call-off."
            )
        )
        formularz = QFormLayout()
        self._nabywca = QLineEdit()
        self._nabywca.setPlaceholderText("nazwa nabywcy, który przejmie towar")
        self._nr_vat_nabywcy = QLineEdit()
        self._nr_vat_nabywcy.setPlaceholderText("numer VAT UE nabywcy z prefiksem, np. DE987654321")
        self._nr_vat_wlasny = QLineEdit()
        self._nr_vat_wlasny.setPlaceholderText("numer VAT UE podatnika w kraju magazynu")
        self._data_wysylki = QLineEdit()
        self._data_wysylki.setPlaceholderText("RRRR-MM-DD: dzień wysyłki")
        self._data_wprowadzenia = QLineEdit()
        self._data_wprowadzenia.setPlaceholderText("RRRR-MM-DD: wprowadzenie do magazynu (start terminu)")
        self._wartosc = QLineEdit()
        self._wartosc.setPlaceholderText("cena nabycia albo koszt wytworzenia bez VAT, w zł")
        self._adres_magazynu = QLineEdit()
        self._adres_magazynu.setPlaceholderText("adres magazynu, do którego towar trafia (ewidencja art. 109 ust. 11c)")
        self._opis = QLineEdit()
        self._opis.setPlaceholderText("opis towaru wysyłanego do magazynu")
        self._ilosc = QLineEdit()
        self._ilosc.setPlaceholderText("ilość towaru, np. 120 sztuk")
        formularz.addRow("Nabywca", self._nabywca)
        formularz.addRow("Numer VAT UE nabywcy", self._nr_vat_nabywcy)
        formularz.addRow("Numer VAT UE własny w kraju magazynu (nieobowiązkowy przy wysyłce)", self._nr_vat_wlasny)
        formularz.addRow("Dzień wysyłki", self._data_wysylki)
        formularz.addRow("Wprowadzenie do magazynu", self._data_wprowadzenia)
        formularz.addRow("Wartość bez VAT", self._wartosc)
        formularz.addRow("Adres magazynu", self._adres_magazynu)
        formularz.addRow("Opis towaru", self._opis)
        formularz.addRow("Ilość towaru", self._ilosc)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz wysyłkę")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_call_off`."""
        return {
            "nazwa_nabywcy": self._nabywca.text().strip(),
            "nr_vat_nabywcy": self._nr_vat_nabywcy.text().strip(),
            "nr_vat_wlasny": self._nr_vat_wlasny.text().strip(),
            "data_wysylki": self._data_wysylki.text().strip(),
            "data_wprowadzenia": self._data_wprowadzenia.text().strip(),
            "wartosc": self._wartosc.text(),
            "adres_magazynu": self._adres_magazynu.text().strip(),
            "opis": self._opis.text().strip(),
            "ilosc": self._ilosc.text().strip(),
        }


class RaportKasyDialog(QDialog):
    """Zbiera raport dobowy z kasy rejestrującej (RO) PRZED wywołaniem
    `polecenia.zapisz_raport_kasy`, czyli tej samej funkcji co CLI i strona (reguła 4).

    Człowiek wpisuje sumę brutto z raportu kasy dla jednej stawki i datę raportu. Program
    liczy netto i VAT. Brak stawki albo kwoty idzie do usługi jako pusty napis i jest odmową
    (reguła 5). Kwotę parsuje `core.kwoty`."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Raport kasy (RO)")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Suma brutto z raportu dobowego kasy dla jednej stawki VAT. Program liczy netto i VAT\n"
                "i wpisuje raport do rejestru VAT jako RO."
            )
        )
        formularz = QFormLayout()
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD: dzień, którego dotyczy raport")
        self._brutto = QLineEdit()
        self._brutto.setPlaceholderText("suma brutto z raportu, w zł (z VAT)")
        self._stawka = _lista_wyboru(_wybor_stawek_raportu_kasy(date.today()))
        self._druga_kasa = QCheckBox("To druga kasa z tą samą kwotą tego dnia i stawki (potwierdzam)")
        formularz.addRow("Data raportu", self._data)
        formularz.addRow("Suma brutto z raportu", self._brutto)
        formularz.addRow("Stawka VAT", self._stawka)
        formularz.addRow("", self._druga_kasa)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz raport")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, str]:
        """Napisy z formularza w kształcie argumentów `polecenia.zapisz_raport_kasy`."""
        return {
            "data_raportu": self._data.text().strip(),
            "brutto": self._brutto.text(),
            "stawka": self._stawka.currentData(),
        }

    def potwierdz_druga_kase(self) -> bool:
        """Czy użytkownik potwierdził, że raport to druga kasa z tą samą kwotą tego dnia."""
        return self._druga_kasa.isChecked()


class ParametryKorektyImportuUslug(TypedDict):
    """Argumenty `polecenia.korekta_importu_uslug_zagranicznego` z dialogu (poza `cfg`, `conn`, `kontekst`).
    Daty i kwota są tekstem: waliduje je usługa i zwraca odmowę z komunikatem."""

    faktura_zakupu_id: int
    numer: str
    data_wystawienia: str
    data_otrzymania: str
    data_przyczyny: str
    przyczyna_korekty: str
    kwota_netto_roznicy: str


class KorektaImportuUslugDialog(QDialog):
    """Dane noty korygującej import usług spoza KSeF. Nic nie jest wpisane z góry: daty i przyczynę podaje człowiek,
    a przycisk zapisu jest wyłączony, dopóki brakuje którejś z wymaganych wartości. Odmowy i zdanie o JPK daje usługa
    (`klienci.polecenia.korekta_importu_uslug_zagranicznego`), nie dialog."""

    def __init__(self, faktura_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nota korygująca import usług")
        self._faktura_id = faktura_id
        self._numer = QLineEdit()
        self._data_wystawienia = QLineEdit()
        self._data_wystawienia.setPlaceholderText("RRRR-MM-DD")
        self._data_otrzymania = QLineEdit()
        self._data_otrzymania.setPlaceholderText("RRRR-MM-DD")
        self._data_przyczyny = QLineEdit()
        self._data_przyczyny.setPlaceholderText("RRRR-MM-DD")
        self._przyczyna = QComboBox()
        self._przyczyna.addItem("wybierz przyczynę", None)
        self._przyczyna.addItem("pozostałe", "pozostale")
        self._przyczyna.addItem("błąd rachunkowy (KPiR w miesiącu kosztu pierwotnego)", "blad_rachunkowy")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("np. -200,00")
        formularz = QFormLayout()
        formularz.addRow("Numer noty dostawcy", self._numer)
        formularz.addRow("Data wystawienia noty", self._data_wystawienia)
        formularz.addRow("Data otrzymania noty (miesiąc KPiR przy pozostałych)", self._data_otrzymania)
        formularz.addRow("Data przyczyny (od niej zmienia się VAT)", self._data_przyczyny)
        formularz.addRow("Przyczyna korekty", self._przyczyna)
        formularz.addRow("Różnica netto w walucie faktury, ujemna", self._kwota)
        self._zapisz = QPushButton("Zapisz notę korygującą")
        self._zapisz.setEnabled(False)
        self._anuluj = QPushButton("Anuluj")
        self._anuluj.clicked.connect(self.reject)
        self._zapisz.clicked.connect(self.accept)
        for pole in (self._numer, self._data_wystawienia, self._data_otrzymania, self._data_przyczyny, self._kwota):
            pole.textChanged.connect(self._odswiez)
        self._przyczyna.currentIndexChanged.connect(self._odswiez)
        przyciski = QHBoxLayout()
        przyciski.addStretch(1)
        przyciski.addWidget(self._anuluj)
        przyciski.addWidget(self._zapisz)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addLayout(przyciski)

    def przyczyna(self) -> str:
        """Kod przyczyny (`pozostale` albo `blad_rachunkowy`); pusty napis, gdy nic nie wybrano."""
        return self._przyczyna.currentData() or ""

    def data_otrzymania_tekst(self) -> str:
        return self._data_otrzymania.text().strip()

    def zapisz_wlaczony(self) -> bool:
        return self._zapisz.isEnabled()

    def _odswiez(self) -> None:
        wymagane = (
            self._numer.text().strip(),
            self._data_wystawienia.text().strip(),
            self._data_otrzymania.text().strip(),
            self._data_przyczyny.text().strip(),
            self._kwota.text().strip(),
        )
        self._zapisz.setEnabled(all(wymagane) and self.przyczyna() != "")

    def parametry(self) -> ParametryKorektyImportuUslug:
        """Argumenty usługi w postaci tekstu: daty i kwotę waliduje usługa i zwraca odmowę z komunikatem."""
        return {
            "faktura_zakupu_id": self._faktura_id,
            "numer": self._numer.text().strip(),
            "data_wystawienia": self._data_wystawienia.text().strip(),
            "data_otrzymania": self._data_otrzymania.text().strip(),
            "data_przyczyny": self._data_przyczyny.text().strip(),
            "przyczyna_korekty": self.przyczyna(),
            "kwota_netto_roznicy": self._kwota.text().strip(),
        }


class ZakupZagranicznyDialog(QDialog):
    """Zbiera dane faktury zagranicznego usługodawcy spoza KSeF PRZED
    wywołaniem `polecenia.dodaj_zakup_zagraniczny` (`uslugi
    .zakupy_zagraniczne`, ta sama funkcja co `kpir zaksieguj
    zakup-zagraniczny` i strona; reguła 4).

    Żadne pole nie ma wartości zgadywanej: kurs NBP i numer tabeli wpisuje
    użytkownik z tabeli NBP z dnia roboczego poprzedzającego dzień
    wystawienia (art. 11a ustawy o PIT i art. 31a ustawy o VAT);
    „wliczyć obcy VAT do kosztów" to lista z pozycją „— wybierz —", bo
    `bool` nie ma stanu „nie wybrano". Kwoty idą do usługi jako napisy —
    parsuje je `core.kwoty`.

    Przycisk „Pobierz z NBP" (api.nbp.pl, tylko na kliknięcie, nigdy w
    tle) woła ten sam adapter co CLI i strona
    (`polecenia.pobierz_kurs_nbp`) i tylko PODSTAWIA propozycję do pól
    kursu i tabeli: zapis do ksiąg i tak następuje dopiero, gdy
    użytkownik potwierdzi go przyciskiem „Dodaj i zaksięguj". Program
    sam z siebie nie wpisuje pobranego kursu nigdzie."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        parent: QWidget | None = None,
        *,
        client_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        # Punkt wstrzyknięcia klienta HTTP dla testów (httpx z atrapą) —
        # ten sam wzorzec co `KreatorFakturyDialog.__init__`; None
        # (domyślne, produkcyjne) oznacza prawdziwą sieć.
        self._client = client_testowy
        # Id jedności dialogu: zapytanie zlecone przez wcześniej zamknięty dialog wraca z tym samym
        # id, więc wspólny id wpisałby jego kurs w pola tego dialogu. Odpowiedź cudza jest odrzucana.
        self._id_kurs_nbp = f"faktury_zakupu_kurs_nbp:{uuid.uuid4().hex}"
        #: Który kurs wraca z pobrania: "pit" (koszt) albo "vat" (dzień obowiązku).
        self._cel_kursu = "pit"
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym zleceniu
        #: (`dialogi.PowlokaEkranu`); dialog jest modalny, więc jak w
        #: kreatorze bez `na_zmiane_podmiotu`.
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self.setWindowTitle("Dodaj fakturę zagraniczną (poza KSeF)")

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Import usług: koszt w KPIR w złotych po kursie NBP, a w rejestrze\n"
                "VAT i JPK_V7M podatek należny i naliczony po obu stronach, stawką wybraną niżej\n"
                "(import usług albo dostawa towaru z art. 17).\n"
                "Dzień obowiązku to wcześniejsza z dat wykonania i zapłaty: kurs VAT z dnia przed nim,\n"
                "kurs kosztu PIT z dnia przed wystawieniem."
            )
        )

        formularz = QFormLayout()
        self._numer = QLineEdit()
        self._dostawca = QLineEdit()
        self._kraj = QLineEdit()
        self._kraj.setPlaceholderText("np. IE, US")
        self._nr_vat = QLineEdit()
        self._nr_vat.setPlaceholderText("np. IE1234567T")
        self._adres = QLineEdit()
        self._adres.setPlaceholderText("wymagany, gdy kraj nie jest PL (K_5B w JPK_PKPiR)")
        self._data_wystawienia = PoleDatyBezWartosciPoczatkowej()
        self._data_zaplaty = PoleDatyBezWartosciPoczatkowej()
        self._data_wykonania = PoleDatyBezWartosciPoczatkowej()
        self._waluta = QLineEdit()
        self._waluta.setPlaceholderText("np. EUR, USD, PLN")
        self._netto = QLineEdit()
        self._netto.setPlaceholderText("netto w walucie faktury")
        self._vat = QLineEdit()
        self._vat.setPlaceholderText("polski VAT z faktury, jeśli jest")
        self._kurs = QLineEdit()
        self._kurs.setPlaceholderText("np. 4,3100 (puste dla PLN)")
        self._tabela = QLineEdit()
        self._tabela.setPlaceholderText("np. 123/A/NBP/2026")
        self._kurs_vat = QLineEdit()
        self._kurs_vat.setPlaceholderText("np. 4,2000 (puste dla PLN)")
        self._tabela_vat = QLineEdit()
        self._tabela_vat.setPlaceholderText("np. 123/A/NBP/2026")
        self._przycisk_nbp_vat = QPushButton("Pobierz z NBP (VAT)")
        self._zwolniona = QComboBox()
        for wartosc, etykieta in _TAK_NIE_BEZ_WYBORU:
            self._zwolniona.addItem(etykieta, wartosc)
        self._przycisk_nbp = QPushButton("Pobierz z NBP")
        # Jawny wybór „niezapłacona”: pusta data zapłaty bez tego znacznika to brak odpowiedzi, a program nie zgaduje.
        self._niezaplacona = QCheckBox("Faktura jeszcze niezapłacona (obowiązek VAT przypada z wykonaniem usługi)")
        self._potwierdz_art_28b = QCheckBox("Potwierdzam: usługa ma miejsce świadczenia w Polsce (art. 28b); bez tego program odmówi")
        self._przycisk_nbp.setToolTip(
            "Kurs kosztu PIT: średni NBP z ostatniego dnia roboczego przed datą wystawienia "
            "(art. 11a ust. 2 ustawy o PIT). Podstawia PROPOZYCJĘ do pól kursu i tabeli; "
            "zapis następuje dopiero po „Dodaj i zaksięguj”."
        )
        self._przycisk_nbp_vat.setToolTip(
            "Kurs VAT: średni NBP z ostatniego dnia roboczego przed dniem obowiązku podatkowego "
            "(art. 31a ust. 1 ustawy o VAT). Dzień obowiązku to wcześniejsza z dat wykonania "
            "usługi i zapłaty (art. 19a ust. 1 i 8). Podstawia PROPOZYCJĘ do pól kursu VAT i tabeli."
        )
        self._etykieta_nbp = QLabel("")
        self._etykieta_nbp.setWordWrap(True)
        self._etykieta_nbp.setObjectName("kurs_nbp_wynik")
        self._vat_do_kosztow = QComboBox()
        for wartosc, etykieta in _TAK_NIE_BEZ_WYBORU:
            self._vat_do_kosztow.addItem(etykieta, wartosc)
        self._kolumna = QComboBox()
        for kod, etykieta in _KOLUMNY_KOSZTU:
            self._kolumna.addItem(etykieta, kod)
        self._kolumna.setCurrentIndex(self._kolumna.findData("15"))
        self._srodek_trwaly = QCheckBox("Faktura dotyczy środka trwałego")
        self._odliczenie = _combo_odliczenia_importu()
        self._proporcja_szacunkowa = QLineEdit()
        self._proporcja_szacunkowa.setPlaceholderText("np. 0,6, tylko przy „proporcja z art. 90” albo „pojazd”, gdy program nie zna proporcji")
        # Ten sam zestaw co przy zakupie z KSeF: bez wyboru program przy pojazd-50 odmawia, bez_limitu to zakup spoza limitu.
        self._combo_samochod = QComboBox()
        self._combo_samochod.addItem("— brak —", None)
        for kod, etykieta in (
            ("ubezpieczenie", "składka na ubezpieczenie samochodu (pkt 47)"),
            ("uzywanie_mieszane", "koszt używania, samochód także do celów prywatnych (pkt 46a)"),
            ("poza_majatkiem", "samochód spoza majątku firmy, koszty w 20 % (pkt 46)"),
            ("bez_limitu", "zakup, którego limit nie dotyczy (np. nie samochód osobowy)"),
        ):
            self._combo_samochod.addItem(etykieta, kod)
        self._pole_samochod_wartosc = QLineEdit()
        self._pole_samochod_wartosc.setPlaceholderText("tylko przy składce: wartość samochodu do ubezpieczenia w zł")
        self._opis = QLineEdit()
        self._towar_art17 = PoleWyboruZawijane("Dostawa towaru od podatnika bez siedziby w Polsce, nabywca rozlicza VAT (art. 17 ust. 1 pkt 5)")
        self._stawka = QComboBox()
        self._stawka.addItem("— wybierz —", None)
        for stawka in ("23", "8", "5"):
            self._stawka.addItem(f"{stawka} %", stawka)
        self._oswiadczenie = PoleWyboruZawijane(
            "Dostawca ma oświadczenie: bez siedziby w Polsce (albo stałe miejsce nie uczestniczy, art. 17 ust. 1a), "
            "bez rejestracji VAT w Polsce, dostawa nie jest WDT ani sprzedażą na odległość, towar nie jest "
            "gazem, energią ani bonem"
        )
        self._zaplata_calosc = PoleWyboruZawijane(
            "Zapłacono całą fakturę przed dniem dostawy (art. 19a ust. 8); bez tego program nie przyjmie daty zapłaty przed dostawą"
        )
        formularz.addRow("Numer faktury:", self._numer)
        formularz.addRow("Usługodawca:", self._dostawca)
        formularz.addRow("Kraj (kod):", self._kraj)
        formularz.addRow("Numer VAT:", self._nr_vat)
        formularz.addRow("Adres dostawcy (K_5B):", self._adres)
        formularz.addRow("Data wystawienia:", self._data_wystawienia)
        self._data_zaplaty.setToolTip(
            "Dzień, w którym zapłacono całość. Przy metodzie kasowej VAT zapłatę w częściach rozlicz poza programem."
        )
        formularz.addRow("Data zapłaty całości:", self._data_zaplaty)
        formularz.addRow("", self._niezaplacona)
        formularz.addRow("Data wykonania usługi:", self._data_wykonania)
        formularz.addRow("Waluta:", self._waluta)
        formularz.addRow("Netto:", self._netto)
        formularz.addRow("Polski VAT (opcjonalnie):", self._vat)
        pasek_kurs = QHBoxLayout()
        pasek_kurs.addWidget(self._kurs, 1)
        pasek_kurs.addWidget(self._przycisk_nbp)
        formularz.addRow("Kurs NBP, koszt PIT:", pasek_kurs)
        formularz.addRow("Tabela NBP, koszt PIT:", self._tabela)
        pasek_kurs_vat = QHBoxLayout()
        pasek_kurs_vat.addWidget(self._kurs_vat, 1)
        pasek_kurs_vat.addWidget(self._przycisk_nbp_vat)
        formularz.addRow("Kurs NBP VAT (dzień obowiązku):", pasek_kurs_vat)
        formularz.addRow("Tabela NBP VAT:", self._tabela_vat)
        formularz.addRow("Usługa zwolniona u usługodawcy (art. 17 ust. 1k od 1.01.2027):", self._zwolniona)
        formularz.addRow("", self._etykieta_nbp)
        formularz.addRow("Wliczyć obcy VAT do kosztów:", self._vat_do_kosztow)
        formularz.addRow("Prawo do odliczenia VAT z importu:", self._odliczenie)
        formularz.addRow("Proporcja szacunkowa (art. 90 ust. 8):", self._proporcja_szacunkowa)
        formularz.addRow("Samochód osobowy (limit kosztu, bez leasingu):", self._combo_samochod)
        formularz.addRow("Wartość samochodu do ubezpieczenia:", self._pole_samochod_wartosc)
        formularz.addRow("", self._towar_art17)
        formularz.addRow("Stawka VAT (import usług: wymagana; dostawa towaru z art. 17):", self._stawka)
        formularz.addRow("", self._potwierdz_art_28b)
        formularz.addRow("", self._oswiadczenie)
        formularz.addRow("", self._zaplata_calosc)
        formularz.addRow("Kolumna kosztu:", self._kolumna)
        formularz.addRow("", self._srodek_trwaly)
        formularz.addRow("Opis (opcjonalnie):", self._opis)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Dodaj i zaksięguj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

        self._waluta.textEdited.connect(self._wyczysc_kursy)
        for pole_daty in (self._data_wystawienia, self._data_zaplaty, self._data_wykonania):
            pole_daty.userDateChanged.connect(self._wyczysc_kursy)
        self._niezaplacona.toggled.connect(self._przelacz_niezaplacona)
        self._towar_art17.toggled.connect(self._przelacz_towar_art17)
        self._zapytanie_kursu: tuple[str, date | None] = ("", None)
        self._przycisk_nbp.clicked.connect(lambda: self._pobierz_kurs_nbp("pit"))
        self._przycisk_nbp_vat.clicked.connect(lambda: self._pobierz_kurs_nbp("vat"))
        # Odpowiedzi wątku przychodzą ROZGŁOSZENIOWO; własny id + `przyjmij`
        # odsiewają cudze (ten sam wzorzec co kreator faktury).
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(self._id_kurs_nbp, self._blad)
        # Dialog o życiu krótszym niż aplikacja: bez wyrejestrowania ponowne
        # otwarcie rzuciłoby `ValueError` w `RouterBledow.zarejestruj`.
        self.finished.connect(self._wyrejestruj_bledy)

    def parametry(self) -> ParametryZakupuZagranicznego:
        """Argumenty `polecenia.dodaj_zakup_zagraniczny` (poza `cfg`,
        `conn`, `kontekst`). Puste pola opcjonalne to `None`; walidacja
        należy do usługi."""
        wykonania = self._data_wykonania.wartosc()
        wystawienia = self._data_wystawienia.wartosc()
        samochod_rodzaj, samochod_wartosc = _samochod_z_pol(self._combo_samochod, self._pole_samochod_wartosc)
        return {
            "data_wykonania": wykonania.isoformat() if wykonania else "",
            "numer_faktury": self._numer.text().strip(),
            "nazwa_dostawcy": self._dostawca.text().strip(),
            "kraj_dostawcy": self._kraj.text().strip(),
            "nr_vat_dostawcy": self._nr_vat.text().strip(),
            "adres_dostawcy": self._adres.text().strip() or None,
            "data_wystawienia": wystawienia.isoformat() if wystawienia else "",
            "data_zaplaty": self._data_zaplaty_formularza(),
            "waluta": self._waluta.text().strip(),
            "kwota_netto": self._netto.text().strip(),
            "kwota_vat": self._vat.text().strip() or None,
            "kurs_nbp": self._kurs.text().strip() or None,
            "tabela_nbp": self._tabela.text().strip() or None,
            "kurs_vat": self._kurs_vat.text().strip() or None,
            "tabela_vat": self._tabela_vat.text().strip() or None,
            "usluga_zwolniona": self._zwolniona.currentData(),
            "vat_do_kosztow": self._vat_do_kosztow.currentData(),
            "odliczenie": self._odliczenie.currentData(),
            "proporcja_szacunkowa": self._proporcja_szacunkowa.text().strip() or None,
            "samochod_rodzaj": samochod_rodzaj,
            "samochod_wartosc_ubezpieczenia": samochod_wartosc,
            "opis": self._opis.text().strip() or None,
            "towar_art17": self._towar_art17.isChecked(),
            "stawka_vat": self._stawka.currentData(),
            # Brak zaznaczenia to brak oświadczenia, a nie odpowiedź „nie” (reguła 5).
            "oswiadczenie_art17": self._oswiadczenie.isChecked() if self._towar_art17.isChecked() else None,
            # Potwierdzenie całości dotyczy tylko dostawy z zapłatą przed dniem dostawy (art. 19a ust. 8).
            "zaplata_calosc": self._zaplata_calosc.isChecked() if self._towar_art17.isChecked() else None,
            "potwierdzam_art_28b": self._potwierdz_art_28b.isChecked(),
        }

    def accept(self) -> None:
        """Brak daty zapłaty i znacznika „niezapłacona” zatrzymuje się przed zamknięciem: okno zostaje z wpisanymi
        danymi, a nie znika razem z formularzem (reguła 5, bez wartości domyślnej). Tak samo dostawa towaru z art. 17
        bez kolumny kosztu: usługa odmawia, ale dopiero po zamknięciu, więc okno pyta przed nim."""
        try:
            self.parametry()
        except NieprawidloweDaneError as blad:
            QMessageBox.warning(self, "Brak daty zapłaty", str(blad))
            return
        if self._towar_art17.isChecked() and self.kolumna_kosztu() is None:
            QMessageBox.warning(
                self,
                "Brak kolumny kosztu",
                "Dostawa towaru z art. 17 wymaga kolumny kosztu KPiR: wybierz ja w polu „Kolumna kosztu”. "
                "Formularz zostaje z wpisanymi danymi.",
            )
            return
        super().accept()

    def kolumna_kosztu(self) -> str | None:
        # Pusty wybór (dostawa towaru art. 17 bez kolumny) to `None`: usługa odmawia, a nie przyjmuje 15.
        if self._kolumna.currentIndex() < 0:
            return None
        return str(self._kolumna.currentData())

    def srodek_trwaly(self) -> bool:
        return self._srodek_trwaly.isChecked()

    def _przelacz_towar_art17(self, zaznaczona: bool) -> None:
        """Dostawa towaru z art. 17 nie ma domyślnej kolumny kosztu: zaznaczenie zdejmuje wybór, odznaczenie przywraca 15
        (import usług)."""
        if zaznaczona:
            self._kolumna.setCurrentIndex(-1)
        else:
            self._kolumna.setCurrentIndex(self._kolumna.findData("15"))

    def _przelacz_niezaplacona(self, zaznaczona: bool) -> None:
        """Zaznaczenie „niezapłacona” czyści i blokuje pole daty zapłaty; odznaczenie je odblokowuje."""
        if zaznaczona:
            self._data_zaplaty.wyczysc_wybor()
        self._data_zaplaty.setEnabled(not zaznaczona)
        self._wyczysc_kursy()

    def _data_zaplaty_formularza(self) -> str:
        """Data zapłaty z formularza jako tekst. Pusta to tylko jawne „niezapłacona”; pusta bez znacznika to odmowa."""
        zaplaty = self._data_zaplaty.wartosc()
        if zaplaty is not None:
            return zaplaty.isoformat()
        if self._niezaplacona.isChecked():
            return ""
        raise NieprawidloweDaneError(
            "Podaj datę zapłaty albo zaznacz, że faktura jest niezapłacona: dzień obowiązku VAT zależy od tej "
            "decyzji (art. 19a ust. 1 i 8 ustawy o VAT)."
        )

    def _dzien_obowiazku_vat(self) -> date:
        """Dzień obowiązku podatkowego z formularza. Liczy go usługa
        (`polecenia.dzien_obowiazku_importu`); okno tylko przekazuje daty."""
        wykonania = self._data_wykonania.wartosc()
        wystawienia = self._data_wystawienia.wartosc()
        if wykonania is None or wystawienia is None:
            raise NieprawidloweDaneError(
                "Podaj datę wykonania usługi i wystawienia: dzień obowiązku to wcześniejsza z dat wykonania "
                "i zapłaty (art. 19a ust. 1 i 8 ustawy o VAT), a od niego zależy kurs VAT."
            )
        return polecenia.dzien_obowiazku_importu(
            wykonania.isoformat(), wystawienia.isoformat(), self._data_zaplaty_formularza()
        )

    def _biezace_zapytanie(self, cel: str) -> tuple[str, date | None]:
        """Waluta i dzień kursu z tego, co stoi w formularzu teraz."""
        waluta = self._waluta.text().strip().upper()
        if cel != "vat":
            return waluta, self._data_wystawienia.wartosc()
        try:
            return waluta, self._dzien_obowiazku_vat()
        except NieprawidloweDaneError:
            return waluta, None

    def _wyczysc_kursy(self) -> None:
        """Kurs i tabela należą do waluty i dnia, więc po ich zmianie nie mogą zostać w polach."""
        for pole in (self._kurs, self._tabela, self._kurs_vat, self._tabela_vat):
            pole.clear()

    def _pobierz_kurs_nbp(self, cel: str) -> None:
        """Pobranie kursu WYŁĄCZNIE na kliknięcie (nigdy w tle i nigdy
        bez pytania o walutę i dzień): bez tych danych program nie
        zgaduje, dla czego szukać ostatniego dnia roboczego. `cel` = "pit"
        (dzień wystawienia) albo "vat" (dzień obowiązku). Wynik to
        podmiana zawartości pól kursu i tabeli — do ksiąg trafia dopiero
        po „Dodaj i zaksięguj”."""
        waluta = self._waluta.text().strip().upper()
        if not waluta:
            self._etykieta_nbp.setText(
                "Podaj walutę faktury — kurs pobieramy dla konkretnego kodu (np. EUR)."
            )
            return
        if waluta == "PLN":
            self._etykieta_nbp.setText(
                "Faktura w PLN nie ma kursu NBP — zostaw pola kursu i tabeli puste."
            )
            return
        if cel == "vat":
            try:
                dzien = self._dzien_obowiazku_vat()
            except NieprawidloweDaneError as blad:
                self._etykieta_nbp.setText(str(blad))
                return
        else:
            wystawienia = self._data_wystawienia.wartosc()
            if wystawienia is None:
                self._etykieta_nbp.setText(
                    "Podaj datę wystawienia — kurs szukamy z ostatniego dnia roboczego "
                    "przed tą datą (art. 11a ust. 2 ustawy o PIT)."
                )
                return
            dzien = wystawienia
        self._cel_kursu = cel
        self._zapytanie_kursu = (waluta, dzien)
        self._przycisk_nbp.setEnabled(False)
        self._przycisk_nbp_vat.setEnabled(False)
        self._etykieta_nbp.setText("Pobieranie z api.nbp.pl…")
        self._kontekst.wyslij(
            self._watek,
            self._id_kurs_nbp,
            polecenia.pobierz_kurs_nbp,
            waluta=waluta,
            na_dzien=dzien,
            client=self._client,
            opis=f"Pobranie kursu NBP{' VAT' if cel == 'vat' else ''} dla {waluta} na dzień {dzien.isoformat()}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia != self._id_kurs_nbp:
            return
        # Zapadka na zaległe odpowiedzi (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_nbp.setEnabled(True)
        self._przycisk_nbp_vat.setEnabled(True)
        assert isinstance(wynik, WynikKursu)
        if wynik.blad is None and self._zapytanie_kursu != self._biezace_zapytanie(self._cel_kursu):
            # Waluta albo data zmieniła się, zanim NBP odpowiedział: ten kurs dotyczy innej faktury.
            self._etykieta_nbp.setText("Waluta albo daty zmieniły się w trakcie pobierania. Pobierz kurs ponownie.")
            return
        if wynik.blad is None:
            # Podmiana pól to PROPOZYCJA od kliknięcia użytkownika: kurs
            # wchodzi do faktury dopiero z potwierdzonym zapisem dialogu.
            kurs_pole, tabela_pole = (
                (self._kurs_vat, self._tabela_vat)
                if self._cel_kursu == "vat"
                else (self._kurs, self._tabela)
            )
            kurs_pole.setText(wynik.kurs_do_wpisania or "")
            tabela_pole.setText(wynik.tabela or "")
        self._etykieta_nbp.setText(wynik.komunikat)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        self._przycisk_nbp.setEnabled(True)
        self._przycisk_nbp_vat.setEnabled(True)
        self._etykieta_nbp.setText(
            f"NIE POBRANO kursu: {wyjatek} Nic nie zostało wpisane; spróbuj ponownie "
            "albo wpisz kurs i numer tabeli ręcznie."
        )

    def _wyrejestruj_bledy(self) -> None:
        self._watek.router_bledow.wyrejestruj(self._id_kurs_nbp)


#: (kod, etykieta) — jak `_ODLICZENIA`, ale z placeholderem NA PIERWSZYM
#: MIEJSCU: `ZadekretujFaktureZakupuDialog` (tor ksiąg handlowych) nie
#: może wystartować z żadną z trzech wartości wybraną automatycznie —
# inaczej niż
#: `ZaksiegujZakupDialog` (tor KPIR), którego domyślnik nie dotyczy.
_ODLICZENIA_BEZ_WYBORU: tuple[tuple[str | None, str], ...] = (
    (None, "— wybierz —"),
    *_ODLICZENIA,
)

#: To samo dla środka trwałego: `bool` nie ma stanu „nie wybrano", więc
#: pole jest listą trzech pozycji zamiast checkboxa — checkbox
#: odznaczony wygląda identycznie jak checkbox, którego nikt nie
# dotknął, i podstawiłby `False` po cichu.
_TAK_NIE_BEZ_WYBORU: tuple[tuple[bool | None, str], ...] = (
    (None, "— wybierz —"),
    (True, "Tak"),
    (False, "Nie"),
)



class OdliczenieImportuDialog(QDialog):
    """Wybór prawa do odliczenia VAT dla faktury spoza KSeF zapisanej bez niego (sprzed migracji 0216).
    Zapis robi ekran wywołaniem `polecenia.ustaw_odliczenie_zakupu_zagranicznego`; pusty wybór
    to brak zapisu, a usługa odmawia tam, gdzie import ma VAT."""

    def __init__(self, numer_faktury: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Prawo do odliczenia importu usług")
        uklad = QVBoxLayout(self)
        # Napis jest długi: zawijanie trzyma szerokość okna w granicach ekranu laptopa.
        opis = QLabel(
            f"Faktura {numer_faktury}: ustawiasz albo zmieniasz prawo do odliczenia VAT z importu usług i dopisujesz "
            "datę zapłaty, gdy nie była znana przy zapisie. Faktura zapisana bez prawa (sprzed migracji 0216) "
            "blokuje JPK za swój okres, dopóki go nie wybierzesz."
        )
        opis.setWordWrap(True)
        uklad.addWidget(opis)
        formularz = QFormLayout()
        self._odliczenie = _combo_odliczenia_importu()
        formularz.addRow("Prawo do odliczenia VAT:", self._odliczenie)
        self._proporcja_szacunkowa = QLineEdit()
        self._proporcja_szacunkowa.setPlaceholderText("np. 0,6, tylko przy „proporcja z art. 90” albo „pojazd”, gdy program nie zna proporcji")
        formularz.addRow("Proporcja szacunkowa (art. 90 ust. 8):", self._proporcja_szacunkowa)
        # Rodzaj zmiany jest potrzebny, gdy zmiana wypada w innym miesiącu niż import i nie jest dopisaniem zapłaty
        # na „brak” przy metodzie kasowej. Pusty wybór to brak odpowiedzi, a usługa wtedy pyta odmową.
        self._rodzaj = QComboBox()
        self._rodzaj.addItem("nie dotyczy (ten sam miesiąc albo dopisana zapłata przy „brak”)", None)
        self._rodzaj.addItem("poprawa błędu (rejestr VAT w miesiącu importu, KPiR w miesiącu kosztu)", "poprawa_bledu")
        self._rodzaj.addItem("zmiana przeznaczenia (art. 91, program odmawia)", "zmiana_przeznaczenia")
        formularz.addRow("Rodzaj zmiany:", self._rodzaj)
        # VAT w koszcie KPiR przy księgowaniu: pole jest potrzebne tylko wtedy, gdy program o nie poprosi. Pusty
        # tekst to brak odpowiedzi; kwotę czyta usługa, a okno jej nie liczy.
        self._vat_zaksiegowany = QLineEdit()
        self._vat_zaksiegowany.setPlaceholderText("puste, chyba że program poprosi")
        formularz.addRow("VAT w koszcie KPiR (zł):", self._vat_zaksiegowany)
        # Data zapłaty dopisywana po zapisie: potrzebna, gdy zwiększenie odliczenia dotyczy zapłaconej faktury na metodzie
        # kasowej. Pusta to brak zapłaty. Inna data niż zapisana zastępuje zapisaną, jak przy WNT (stara zostaje w dzienniku).
        self._data_zaplaty = QLineEdit()
        self._data_zaplaty.setPlaceholderText("RRRR-MM-DD, gdy faktura jest już zapłacona")
        formularz.addRow("Data zapłaty całości (metoda kasowa):", self._data_zaplaty)
        uklad.addLayout(formularz)
        # Potwierdzenie dla zamkniętego miesiąca KPiR: bez niego program odmawia korekty kosztu, a z nim zmienia tylko rejestr VAT.
        self._koszt_poza_programem = QCheckBox(
            "Korektę kosztu za zamknięty miesiąc KPiR rozliczam poza programem (bez tego zmiana w zamkniętym miesiącu jest odmawiana)"
        )
        uklad.addWidget(self._koszt_poza_programem)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def odliczenie(self) -> str | None:
        return self._odliczenie.currentData()

    def proporcja_szacunkowa(self) -> str | None:
        return self._proporcja_szacunkowa.text().strip() or None

    def rodzaj_zmiany(self) -> str | None:
        return self._rodzaj.currentData()

    def vat_zaksiegowany(self) -> str | None:
        return self._vat_zaksiegowany.text().strip() or None

    def data_zaplaty(self) -> str | None:
        return self._data_zaplaty.text().strip() or None

    def koszt_poza_programem(self) -> bool:
        return self._koszt_poza_programem.isChecked()


class AdresDostawcyDialog(QDialog):
    """Adres dostawcy (K_5B w JPK_PKPiR) faktury spoza KSeF, która go nie ma. Zapis robi ekran wywołaniem
    `polecenia.uzupelnij_adres_dostawcy_zakupu` (ta sama usługa co `kpir zaksieguj adres-dostawcy` i strona).
    Pusty adres odmawia usługa, a okno niczego nie uzupełnia."""

    def __init__(self, numer_faktury: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adres dostawcy faktury spoza KSeF")
        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                f"Faktura {numer_faktury} nie ma adresu dostawcy: JPK_PKPiR za jej okres odmawia, "
                "dopóki go nie wpiszesz."
            )
        )
        formularz = QFormLayout()
        self._adres = QLineEdit()
        self._adres.setPlaceholderText("ulica, kod i miejscowość")
        formularz.addRow("Adres dostawcy (K_5B):", self._adres)
        uklad.addLayout(formularz)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def adres(self) -> str:
        return self._adres.text().strip()


class ZadekretujFaktureZakupuDialog(QDialog):
    """Zbiera parametry dekretacji (konto kosztu, prawo do odliczenia
    VAT, proporcja, środek trwały) PRZED wywołaniem `polecenia
    .zadekretuj_fakture_zakupu` (`uslugi.ksiegi_dokumenty
    .zadekretuj_fakture_zakupu` pod spodem, tor ksiąg handlowych
    ).

    ŻADNE z trzech pól podatkowych nie ma wartości początkowej — przycisk
    „Zadekretuj" jest wyłączony, dopóki wszystkie trzy nie mają
    jednoznacznej odpowiedzi (ten sam wzorzec co pusty powód w
    `PominFaktureZakupuDialog` wyżej). Program nie zgaduje (reguła 5):
    numer konta kosztu nie mówi, czy prawo do odliczenia jest pełne, ani
    czy zakup jest środkiem trwałym.

    Od dotyczy to RÓWNIEŻ terminu płatności
    (`PoleDatyBezWartosciPoczatkowej`): startował dzisiejszą datą, więc
    okno wysyłało do dekretu termin, którego nikt nie podał — a wiersz
    poleceń w tym samym miejscu odmawia (`--termin` wymagany)."""

    def __init__(self, wiersz: WierszFakturyZakupu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zadekretuj fakturę zakupu {wiersz.numer_faktury}")

        self._pole_konto_kosztu = QLineEdit()
        self._pole_konto_kosztu.setPlaceholderText("np. 402 (zwykła faktura, przy ZAL zostaw puste)")
        self._pole_konto_zaliczek = QLineEdit()
        self._pole_konto_zaliczek.setPlaceholderText("np. 221 (tylko faktura zaliczkowa ZAL)")
        self._pole_zaliczki = QLineEdit()
        self._pole_zaliczki.setPlaceholderText("id zaliczek tego dostawcy, po przecinku (tylko faktura końcowa)")
        self._checkbox_nie_rozlicza = QCheckBox("Ta faktura nie rozlicza zaliczek tego dostawcy (dotyczy innej dostawy)")
        self._checkbox_w_biezacym_okresie = QCheckBox(
            "Dzień wykonania leży w zamkniętym okresie: zaksięguj datą wystawienia w okresie bieżącym"
        )

        self._data_termin = PoleDatyBezWartosciPoczatkowej()

        self._combo_odliczenie = QComboBox()
        for kod, etykieta in _ODLICZENIA_BEZ_WYBORU:
            self._combo_odliczenie.addItem(etykieta, kod)

        self._pole_proporcja = QLineEdit()
        self._pole_proporcja.setPlaceholderText("np. 0,5 albo 50% — tylko dla odliczenia częściowego")
        self._pole_proporcja.setEnabled(False)
        self._combo_podstawa = QComboBox()
        self._combo_podstawa.addItem("— wybierz źródło —", "")
        for kod, etykieta in _ZRODLA_PROPORCJI:
            self._combo_podstawa.addItem(etykieta, kod)
        self._combo_podstawa.setEnabled(False)
        self._combo_odliczenie.currentIndexChanged.connect(self._odliczenie_zmienione)

        self._combo_srodek_trwaly = QComboBox()
        for wartosc, etykieta in _TAK_NIE_BEZ_WYBORU:
            self._combo_srodek_trwaly.addItem(etykieta, wartosc)

        formularz = QFormLayout()
        formularz.addRow("Konto kosztu:", self._pole_konto_kosztu)
        formularz.addRow("Konto zaliczek:", self._pole_konto_zaliczek)
        formularz.addRow("Zaliczki do rozliczenia (id):", self._pole_zaliczki)
        formularz.addRow("Nie rozlicza zaliczek:", self._checkbox_nie_rozlicza)
        formularz.addRow("Okres bieżący:", self._checkbox_w_biezacym_okresie)
        formularz.addRow("Termin płatności:", self._data_termin)
        formularz.addRow("Prawo do odliczenia VAT:", self._combo_odliczenie)
        formularz.addRow("Proporcja odliczenia:", self._pole_proporcja)
        formularz.addRow("Źródło proporcji:", self._combo_podstawa)
        formularz.addRow("Środek trwały:", self._combo_srodek_trwaly)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zadekretuj = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zadekretuj.setText("Zadekretuj")
        przycisk_zadekretuj.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                f"Sprzedawca: {wiersz.sprzedawca_nazwa or '(brak)'} — "
                f"brutto {formatuj_kwote(wiersz.brutto)} zł"
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(self._przyciski)

        self._pole_konto_kosztu.textChanged.connect(self._sprawdz_kompletnosc)
        self._pole_konto_zaliczek.textChanged.connect(self._sprawdz_kompletnosc)
        self._data_termin.dateChanged.connect(self._sprawdz_kompletnosc)
        self._combo_odliczenie.currentIndexChanged.connect(self._sprawdz_kompletnosc)
        self._combo_srodek_trwaly.currentIndexChanged.connect(self._sprawdz_kompletnosc)
        self._combo_podstawa.currentIndexChanged.connect(self._sprawdz_kompletnosc)
        self._sprawdz_kompletnosc()

    def _odliczenie_zmienione(self, _indeks: int) -> None:
        self._pole_proporcja.setEnabled(self._combo_odliczenie.currentData() == "czesciowe")
        self._combo_podstawa.setEnabled(self._combo_odliczenie.currentData() == "czesciowe")

    def podstawa_czesciowego(self) -> str | None:
        """Źródło proporcji przy `czesciowe`, inaczej `None`. Pusty wybór też `None`: usługa odmawia."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return self._combo_podstawa.currentData() or None

    def _sprawdz_kompletnosc(self, *_a: object) -> None:
        # Konto kosztu albo konto zaliczek: które z nich, rozstrzyga usługa po rodzaju faktury.
        kompletne = (
            bool(self._pole_konto_kosztu.text().strip() or self._pole_konto_zaliczek.text().strip())
            and self._data_termin.wybrano()
            and self._combo_odliczenie.currentData() is not None
            and self._combo_srodek_trwaly.currentData() is not None
            and (self._combo_odliczenie.currentData() != "czesciowe" or bool(self._combo_podstawa.currentData()))
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(kompletne)

    def konto_kosztu(self) -> str | None:
        """`None`, gdy pole puste: pusty napis usługa uznałaby za konto, a faktura ZAL go nie ma."""
        return self._pole_konto_kosztu.text().strip() or None

    def konto_zaliczek(self) -> str | None:
        return self._pole_konto_zaliczek.text().strip() or None

    def nie_rozlicza_zaliczek(self) -> bool:
        """Decyzja, że ta faktura nie rozlicza zaliczek. Usługa odmawia, gdy zaliczki są też wskazane."""
        return self._checkbox_nie_rozlicza.isChecked()

    def w_biezacym_okresie(self) -> bool:
        """Decyzja, że dzień wykonania w zamkniętym okresie zaksięguje się datą wystawienia w okresie bieżącym."""
        return self._checkbox_w_biezacym_okresie.isChecked()

    def zaliczki(self) -> tuple[int, ...]:
        """Id zaliczek do rozliczenia. Zły zapis to `NieprawidloweDaneError`, jak przy proporcji."""
        return parsuj_liste_id(self._pole_zaliczki.text())

    def termin(self) -> date:
        wybrany = self._data_termin.wartosc()
        # Nieosiągalne przez interfejs: „Zadekretuj" włącza się dopiero,
        # gdy termin jest wybrany (`_sprawdz_kompletnosc`). Zawężenie
        # typu, nie kontrola — odmowa należy do warstwy usług.
        assert wybrany is not None
        return wybrany

    def odliczenie(self) -> str:
        return self._combo_odliczenie.currentData()

    def proporcja(self):
        """`None`, gdy prawo do odliczenia nie jest 'czesciowe' — inaczej
        `Decimal` z `core.kwoty.parsuj_proporcje_ulamek` (ułamek 0-1). Rzuca
        `NieprawidloweDaneError` na nieparsowalny tekst, tak samo jak
        `ZaksiegujZakupDialog.proporcja` wyżej."""
        if self._combo_odliczenie.currentData() != "czesciowe":
            return None
        return parsuj_proporcje_ulamek(self._pole_proporcja.text())

    def srodek_trwaly(self) -> bool:
        return bool(self._combo_srodek_trwaly.currentData())


class ZadekretujFaktureSprzedazyDialog(QDialog):
    """Zbiera konto przychodu i termin płatności PRZED wywołaniem
    `polecenia.zadekretuj_fakture_sprzedazy` (tor ksiąg handlowych,
    Konto przychodu bez wartości początkowej — jak
    `konto_kosztu` w `ZadekretujFaktureZakupuDialog` wyżej, symetrycznie
    dla obu ekranów faktur — i tak samo TERMIN PŁATNOŚCI
    to data
    wymagalności rozrachunku z odbiorcą, a nie fakt wynikający
    z faktury."""

    def __init__(self, numer_faktury: str, brutto: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zadekretuj fakturę sprzedaży {numer_faktury}")

        self._pole_konto_przychodu = QLineEdit()
        self._pole_konto_przychodu.setPlaceholderText("np. 700")

        self._data_termin = PoleDatyBezWartosciPoczatkowej()
        self._forma_zaplaty = QComboBox()
        self._forma_zaplaty.addItems(["", "rachunek", "kasa", "mpp"])

        formularz = QFormLayout()
        formularz.addRow("Konto przychodu:", self._pole_konto_przychodu)
        formularz.addRow("Termin płatności:", self._data_termin)
        formularz.addRow("Forma zapłaty zaliczki (tylko ZAL):", self._forma_zaplaty)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zadekretuj = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zadekretuj.setText("Zadekretuj")
        przycisk_zadekretuj.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(f"Faktura {numer_faktury} — brutto {brutto} zł"))
        uklad.addLayout(formularz)
        uklad.addWidget(self._przyciski)

        self._pole_konto_przychodu.textChanged.connect(self._sprawdz_kompletnosc)
        self._data_termin.dateChanged.connect(self._sprawdz_kompletnosc)
        self._sprawdz_kompletnosc()

    def _sprawdz_kompletnosc(self, *_a: object) -> None:
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self._pole_konto_przychodu.text().strip())
            and self._data_termin.wybrano()
        )

    def konto_przychodu(self) -> str:
        return self._pole_konto_przychodu.text().strip()

    def forma_zaplaty(self) -> str:
        """Forma zapłaty zaliczki; pusta dla faktur innych niż ZAL. Przy ZAL usługa odmawia pustej."""
        return self._forma_zaplaty.currentText()

    def termin(self) -> date:
        wybrany = self._data_termin.wartosc()
        # Jak w `ZadekretujFaktureZakupuDialog.termin` — zawężenie typu,
        # nie kontrola: bez wybranej daty „Zadekretuj" jest wyłączony.
        assert wybrany is not None
        return wybrany


class DokonczenieKsiegowaniaDialog(QDialog):
    """Pyta przed dokończeniem księgowania faktury, która wyszła do KSeF przed awarią.

    Termin płatności pyta tylko tor ksiąg rachunkowych: dekret zakłada rozrachunek z odbiorcą,
    tak samo jak `faktury dokoncz-ksiegowanie --termin` w wierszu poleceń (reguła 4). Pole startuje
    PUSTE (reguła 5): faktura sprzed awarii nie niesie ze sobą terminu, z którego dałoby się go odczytać.

    GTU i TP pyta tylko faktura bez zapisanych oznaczeń (sprzed migracji 0316). Oba pola startują bez
    wartości: program nie zakłada za człowieka ani braku GTU, ani „nie” w TP. Pusty napis w polu kodów
    to nie odpowiedź „bez GTU”, trzeba zaznaczyć przycisk wprost."""

    def __init__(
        self,
        numer_faktury: str,
        parent: QWidget | None = None,
        *,
        termin: bool = True,
        oznaczenia: bool = False,
        forma: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dokończ księgowanie faktury {numer_faktury}")
        self._termin_potrzebny = termin
        self._oznaczenia_potrzebne = oznaczenia
        self._forma_potrzebna = forma
        self._wynik_gtu: frozenset[str] = frozenset()
        self._wynik_tp = False

        formularz = QFormLayout()
        if termin:
            self._data_termin = PoleDatyBezWartosciPoczatkowej()
            formularz.addRow("Termin płatności:", self._data_termin)
        if forma:
            # Pole pokazuje się tylko przy ZAL w księgach spółki (decyduje usługa). Bez wyboru nic nie wchodzi do dekretu.
            self._forma_zaplaty = QComboBox()
            self._forma_zaplaty.addItems(["", "rachunek", "kasa", "mpp"])
            formularz.addRow("Forma zapłaty zaliczki (wymagana):", self._forma_zaplaty)
        if oznaczenia:
            self._gtu = QLineEdit()
            self._gtu.setPlaceholderText("np. 12 albo 01,12")
            self._gtu.setToolTip("Kody GTU po przecinku. Puste pole to nie „bez GTU”: wtedy zaznacz przycisk poniżej.")
            self._bez_gtu = QCheckBox("Faktura bez GTU")
            self._combo_tp = QComboBox()
            self._combo_tp.addItem("— wybierz —")
            self._combo_tp.addItem("tak")
            self._combo_tp.addItem("nie")
            formularz.addRow("Kody GTU:", self._gtu)
            formularz.addRow("", self._bez_gtu)
            formularz.addRow("Nabywca jest podmiotem powiązanym (TP):", self._combo_tp)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_ok = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_ok.setText("Dokończ księgowanie")
        przycisk_ok.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)

        czesci = [
            f"Faktura {numer_faktury} jest już w KSeF — dokończenie dopisuje tylko to, czego w księgach brakuje."
        ]
        if termin:
            czesci.append("Dekret zakłada rozrachunek z odbiorcą, więc potrzebuje terminu płatności.")
        if oznaczenia:
            czesci.append(
                "Faktura nie ma zapisanych oznaczeń GTU i TP (wystawiona przed zapisem tych pól). "
                "Rejestr VAT ich potrzebuje, a program ich nie zgaduje: podaj je."
            )
        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel("\n".join(czesci)))
        uklad.addLayout(formularz)
        uklad.addWidget(self._przyciski)

        if termin:
            self._data_termin.dateChanged.connect(self._sprawdz_kompletnosc)
        if oznaczenia:
            self._gtu.textChanged.connect(self._sprawdz_kompletnosc)
            self._bez_gtu.toggled.connect(self._sprawdz_kompletnosc)
            self._combo_tp.currentIndexChanged.connect(self._sprawdz_kompletnosc)
        if forma:
            self._forma_zaplaty.currentIndexChanged.connect(self._sprawdz_kompletnosc)
        self._sprawdz_kompletnosc()

    def _oznaczenia_wybrane(self) -> bool:
        """Dokładnie jedna odpowiedź o GTU (kody albo „bez GTU”) i wybrane TP."""
        kody_podane = bool(self._gtu.text().strip())
        return kody_podane != self._bez_gtu.isChecked() and self._combo_tp.currentIndex() > 0

    def _sprawdz_kompletnosc(self, *_a: object) -> None:
        gotowe = True
        if self._termin_potrzebny:
            gotowe = gotowe and self._data_termin.wybrano()
        if self._oznaczenia_potrzebne:
            gotowe = gotowe and self._oznaczenia_wybrane()
        if self._forma_potrzebna:
            gotowe = gotowe and self._forma_zaplaty.currentIndex() > 0
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(gotowe)

    def accept(self) -> None:
        """Kody GTU sprawdza się przed zamknięciem, więc zła wartość zostaje w oknie, a nie trafia do usługi."""
        if self._oznaczenia_potrzebne:
            if self._bez_gtu.isChecked():
                self._wynik_gtu = frozenset()
            else:
                try:
                    kody = polecenia.kody_gtu_z_formularza(self._gtu.text())
                except BladFormularzaFakturyError as blad:
                    QMessageBox.warning(self, "Nieprawidłowe GTU", str(blad))
                    return
                # Sam przecinek daje pusty zbiór, a ten to nie odpowiedź „bez GTU”: bez zaznaczenia nic nie wchodzi do rejestru.
                if not kody:
                    QMessageBox.warning(
                        self,
                        "Nieprawidłowe GTU",
                        "Pole „Kody GTU” nie zawiera żadnego kodu. Wpisz kody albo zaznacz „Faktura bez GTU”.",
                    )
                    return
                self._wynik_gtu = kody
            self._wynik_tp = self._combo_tp.currentIndex() == 1
        super().accept()

    def termin(self) -> date:
        wybrany = self._data_termin.wartosc()
        assert wybrany is not None
        return wybrany

    def gtu(self) -> frozenset[str]:
        """Kody GTU z zaakceptowanego dialogu; zbiór pusty to „bez GTU” wybrane wprost."""
        return self._wynik_gtu

    def forma_zaplaty(self) -> str:
        """Forma wybrana w dialogu; pusty napis, gdy pola nie ma (faktura bez wymogu formy)."""
        return self._forma_zaplaty.currentText() if self._forma_potrzebna else ""

    def tp(self) -> bool:
        return self._wynik_tp
