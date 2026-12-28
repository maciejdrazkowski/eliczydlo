"""Okna dialogowe specyficzne dla faktur sprzedaży.

- `PotwierdzenieWysylkiDialog` — potwierdzenie PRZED wywołaniem
  wystawiającego (wysyłka do KSeF jest nieodwracalna). Karmiony
  WYŁĄCZNIE z `faktury.model.podsumuj_pozycje` — ten dialog
  sam niczego nie sumuje ani nie liczy P_18A (GUI jest
  cienkim klientem). Podklasa `dialogi.OknoPotwierdzenia` — to JEDYNE
  miejsce czerwonego przycisku w programie (`test_gui_komponenty
  .test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia` pilnuje
  tego statycznie: rolę czerwonego przycisku wolno nadawać wyłącznie w
  `dialogi.py`), więc ten dialog dziedziczy czerwień zamiast ją
  powtarzać.

- `Modal9aDialog` — stop art. 9a ust. 3 ustawy o PIT. Sprostowanie do
  planu: to NIE jest blokada absolutna, tylko wymuszone,
  ŚWIADOME potwierdzenie — stąd checkbox, który musi zostać zaznaczony,
  zanim przycisk potwierdzający w ogóle da się kliknąć (nie samo "OK").

- `ModalProguOssDialog` — odmowa `oss.prog_przesuniety` (art. 22a ust. 2 ustawy o VAT): dostawa przesuwa
  próg OSS na wystawione wcześniej faktury krajowe. Ten sam kształt potwierdzenia co `Modal9aDialog`.
  Treść wyjątku (`str(wyjatek)`) jest już napisana pod odbiorcę w oknie
  przez `core.stop_9a.sprawdz` — ten dialog jej nie przerabia. Nie
  dziedziczy z `OknoPotwierdzenia` — `_przyciski` musi zostać
  `QDialogButtonBox` (kontrakt testu
  `test_modal_9a_wymaga_zaznaczenia_checkboxa_przed_potwierdzeniem`), a
  bramkowanie przycisku checkboxem nie ma odpowiednika w `gui.dialogi`.
  Zgodnie z komentarzem w `styl.qss` przy roli
  `nieodwracalny` — czerwień stoi WYŁĄCZNIE pod operacją, której nie da
  się cofnąć, a to okno pyta o ŚWIADOME wystawienie, nie samo wysyła —
  przycisk potwierdzający jest więc `glowny` (niebieski)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury.model import PodgladZaliczki, Sumy
from eliczydlo.gui.dialogi import OknoPotwierdzenia
from eliczydlo.gui.uklady import PoleWyboruZawijane

if TYPE_CHECKING:
    from decimal import Decimal


class PotwierdzenieWysylkiDialog(OknoPotwierdzenia):
    """`sumy` to `Sumy` z podsumowania pozycji albo `PodgladZaliczki` z usługi dla ZAL i ROZ;
    dialog czyta z nich tylko brutto i P_18A. `rodzaj` wchodzi do tytułu, np. „faktury zaliczkowej”."""

    def __init__(
        self,
        nabywca_nazwa: str,
        nabywca_nip: str,
        sumy: Sumy | PodgladZaliczki,
        srodowisko: str,
        parent: QWidget | None = None,
        rodzaj: str = "faktury",
        waluta: str = "PLN",
        tryb_vat: str = "",
        *,
        tryb: str,
        rownowartosc_zl: tuple[Decimal, Decimal, Decimal] | None = None,
        zastepuje_numer: str | None = None,
        ostrzezenie_rachunku: str | None = None,
        brak_odczytu_rachunku: str | None = None,
    ) -> None:
        # `tryb` bez wartości domyślnej: online wysyła od razu, offline24 tylko wystawia i dosyła później.
        # Potwierdzenie miało zawsze mówić o natychmiastowej wysyłce, więc tryb musi być podany.
        offline = tryb == "offline"
        rownowartosc = ""
        if rownowartosc_zl is not None:
            netto_zl, vat_zl, brutto_zl = rownowartosc_zl
            rownowartosc = (
                f"Równowartość w zł po kursie VAT: netto {formatuj_kwote(netto_zl)} zł, "
                f"VAT {formatuj_kwote(vat_zl)} zł, brutto {formatuj_kwote(brutto_zl)} zł\n"
            )
        podatek_panstwa = None if isinstance(sumy, PodgladZaliczki) else sumy.vat_panstwa
        skutki = (
            f"Kontrahent: {nabywca_nazwa} (NIP {nabywca_nip})\n"
            + (f"Ta faktura zastępuje fakturę {zastepuje_numer} odrzuconą przez KSeF\n" if zastepuje_numer else "")
            + (f"Status VAT sprzedawcy: {tryb_vat}\n" if tryb_vat else "")
            + f"Kwota brutto: {formatuj_kwote(sumy.brutto)} {'zł' if waluta == 'PLN' else waluta}\n"
            + (f"W tym podatek państwa konsumenta: {formatuj_kwote(podatek_panstwa)}\n" if podatek_panstwa else "")
            + rownowartosc
            + (f"Uwaga, rachunek firmy: {ostrzezenie_rachunku}\n" if ostrzezenie_rachunku else "")
            + (
                f"Nie udało się sprawdzić waluty rachunku firmy: {brak_odczytu_rachunku}. "
                "Decyzja, czy wysłać fakturę mimo tego, należy do Ciebie.\n"
                if brak_odczytu_rachunku
                else ""
            )
            + f"P_18A: {sumy.mpp_obowiazkowy_opis}\n"
            f"Środowisko: {srodowisko.upper()}\n"
            + (
                "Tryb: offline24 — faktura nie idzie do KSeF od razu, dosyłka najpóźniej następnego dnia roboczego.\n"
                "Wystawienia faktury nie da się cofnąć."
                if offline
                else "Tryb: online — faktura idzie do KSeF od razu.\n"
                "Wysyłka do KSeF jest NIEODWRACALNA — faktury nie da się wycofać."
            )
        )
        super().__init__(
            parent,
            f"Potwierdź {'wystawienie' if offline else 'wysyłkę'} {rodzaj}{' offline24' if offline else ' do KSeF'}",
            skutki=skutki,
            napis_potwierdzenia="Wystaw fakturę offline24" if offline else "Wyślij fakturę do KSeF",
        )


class Modal9aDialog(QDialog):
    def __init__(self, tresc_wyjatku: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Art. 9a ust. 3 ustawy o PIT, art. 8 ust. 2 ustawy o zryczałtowanym podatku dochodowym — ryzyko utraty formy opodatkowania (liniowy albo ryczałt)")

        uklad = QVBoxLayout(self)

        naglowek = QLabel("Ryzyko utraty formy opodatkowania (liniowy albo ryczałt): art. 9a ust. 3 ustawy o PIT, art. 8 ust. 2 ustawy o zryczałtowanym podatku dochodowym")
        naglowek.setProperty("rola", "tytul-modala")
        naglowek.setWordWrap(True)
        uklad.addWidget(naglowek)

        etykieta = QLabel(tresc_wyjatku)
        etykieta.setWordWrap(True)
        etykieta.setObjectName("modal_9a_tresc")
        etykieta.setProperty("blad", "true")
        uklad.addWidget(etykieta)

        self._checkbox = PoleWyboruZawijane(
            "Potwierdzam świadomie, że zakres świadczonych usług NIE pokrywa się "
            "z czynnościami wykonywanymi w ramach stosunku pracy u tego kontrahenta."
        )
        self._checkbox.setObjectName("modal_9a_checkbox")
        uklad.addWidget(self._checkbox)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._przycisk_ok = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._przycisk_ok.setText("Wystaw fakturę mimo to")
        # Rola czerwonego przycisku jest zastrzeżona dla
        # `dialogi.OknoPotwierdzenia` (patrz docstring modułu), więc tu
        # przycisk jest niebieski.
        self._przycisk_ok.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        # Sedno: NIE samo "OK" — przycisk potwierdzający jest
        # nieaktywny, dopóki checkbox nie zostanie świadomie zaznaczony.
        self._przycisk_ok.setEnabled(False)
        self._checkbox.toggled.connect(self._przycisk_ok.setEnabled)
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)


class ModalProguOssDialog(QDialog):
    """Odmowa `oss.prog_przesuniety` (art. 22a ust. 2 ustawy o VAT): dostawa przesuwa próg OSS na wystawione
    wcześniej faktury krajowe. Potwierdzenie zapisuje dostawę, a korektę tych faktur wystawia się poza programem.
    Kształt jak `Modal9aDialog`: przycisk nieaktywny, dopóki checkbox nie jest zaznaczony."""

    def __init__(self, tresc_wyjatku: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Próg OSS: przesunięcie na wcześniejsze faktury (art. 22a ust. 2 ustawy o VAT)")

        uklad = QVBoxLayout(self)

        naglowek = QLabel("Dostawa przesuwa próg OSS")
        naglowek.setProperty("rola", "tytul-modala")
        naglowek.setWordWrap(True)
        uklad.addWidget(naglowek)

        etykieta = QLabel(tresc_wyjatku)
        etykieta.setWordWrap(True)
        etykieta.setObjectName("modal_oss_tresc")
        etykieta.setProperty("blad", "true")
        uklad.addWidget(etykieta)

        self._checkbox = QCheckBox(
            "Potwierdzam wystawienie; wcześniej wystawione faktury o późniejszej dacie wymagają korekty."
        )
        self._checkbox.setObjectName("modal_oss_checkbox")
        uklad.addWidget(self._checkbox)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._przycisk_ok = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._przycisk_ok.setText("Wystaw fakturę mimo to")
        self._przycisk_ok.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przycisk_ok.setEnabled(False)
        self._checkbox.toggled.connect(self._przycisk_ok.setEnabled)
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)


#: Rozdzielacze listy odbiorców — ten sam podział, który akceptuje pole
#: tekstowe strony; adresów nie sprawdza tu okno, robi to usługa przed
#: połączeniem (`uslugi.mail._odbiorcy`).
_ROZDZIELACZE_ODBIORCOW = re.compile(r"[,;\s]+")


class WyslijFaktureMailaDialog(QDialog):
    """Zbiera odbiorców i opcjonalną treść PRZED zleceniem wysyłki faktury
    e-mailem (`polecenia.wyslij_fakture_email`). Anulowanie nie zleca
    niczego; przycisk „Wyślij" jest nieaktywny, dopóki pole odbiorców jest
    puste, bo list bez adresata to odmowa usługi, nie operacja."""

    def __init__(self, numer_faktury: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Wyślij fakturę {numer_faktury} e-mailem")

        self._pole_odbiorcy = QLineEdit()
        self._pole_odbiorcy.setPlaceholderText("nabywca@example.test, ksiegowa@example.test")
        self._pole_tresc = QPlainTextEdit()
        self._pole_tresc.setPlaceholderText("Domyślnie program sam napisze, że w załączeniu jest faktura (PDF i XML).")

        formularz = QFormLayout()
        formularz.addRow("Odbiorcy:", self._pole_odbiorcy)
        formularz.addRow("Treść:", self._pole_tresc)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_wyslij = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_wyslij.setText("Wyślij e-mailem")
        przycisk_wyslij.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(f"Faktura {numer_faktury} — list z PDF i XML wyśle wątek roboczy."))
        uklad.addLayout(formularz)
        uklad.addWidget(self._przyciski)

        self._pole_odbiorcy.textChanged.connect(self._sprawdz_kompletnosc)
        self._sprawdz_kompletnosc()

    def _sprawdz_kompletnosc(self, *_a: object) -> None:
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self.odbiorcy())
        )

    def odbiorcy(self) -> tuple[str, ...]:
        return tuple(a for a in _ROZDZIELACZE_ODBIORCOW.split(self._pole_odbiorcy.text()) if a)

    def tresc(self) -> str | None:
        napis = self._pole_tresc.toPlainText().strip()
        return napis or None
