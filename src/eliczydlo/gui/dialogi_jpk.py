"""Okna dialogowe ekranu "VAT i JPK".

Wysyłka JPK jest nieodwracalna i idzie do urzędu, więc przed wysyłką
jest potwierdzenie z okresem, kwotami i środowiskiem — analogicznie do
potwierdzenia wysyłki faktury.

`PotwierdzenieWysylkiJPKDialog` jest karmiony WYŁĄCZNIE z
`jpk.dane.DaneOkresuJPK` (już policzone przez wątek roboczy) — ten dialog
sam niczego nie sumuje ani nie zaokrągla (GUI jest
cienkim klientem), tylko wybiera tryb autoryzacji (decyzja użytkownika,
nie wyliczenie).

Podklasa `dialogi.OknoPotwierdzenia` — to JEDYNE miejsce czerwonego
przycisku w programie (`test_gui_komponenty
.test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia` pilnuje
tego statycznie: rolę czerwonego przycisku wolno nadawać wyłącznie w
`dialogi.py`). Combo trybu autoryzacji (i ewentualna etykieta o braku
danych autoryzujących) są wstawiane do JUŻ zbudowanego układu rodzica,
między bannerem a rzędem przycisków — jedyne miejsce, gdzie ten dialog
musi znać wewnętrzną kolejność widżetów `OknoPotwierdzenia`."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui.dialogi import OknoPotwierdzenia
from eliczydlo.jpk.dane import DaneOkresuJPK

#: (kod, etykieta) — dwa tryby `jpk.bramka.TrybAutoryzacji`; wybór jest
#: decyzją użytkownika (który sekret ma gotowy), nie regułą domenową.
#:
#: Zastrzeżenie „osoba fizyczna" przy danych autoryzujących nie jest
#: ozdobnikiem etykiety, tylko przepisaniem bramki, która już istnieje:
#: `jpk.bramka.sprawdz_tryb_autoryzacji` ODMAWIA tego trybu podmiotowi
#: innemu niż JDG, bo kwota przychodu z zeznania jest daną z PIT-u
# konkretnego człowieka, a spółka PIT-u nie składa (brak
#: Do okno oferowało tu wybór, który dla spółki kończył się
#: odmową dopiero po naciśnięciu „Wyślij JPK_V7M" — czyli po
#: potwierdzeniu operacji nieodwracalnej.
_TRYBY_AUTORYZACJI: tuple[tuple[str, str], ...] = (
    ("token_eus", "token e-US (domyślnie)"),
    (
        "dane_autoryzujace",
        "dane autoryzujące (NIP + przychód 2024 z PIT — tylko osoba "
        "fizyczna, wariant zapasowy)",
    ),
)

#: Zdanie pod listą trybów, gdy podmiot NIE jest osobą fizyczną. Mówi to
#: samo, co odmowa `sprawdz_tryb_autoryzacji`, tylko ZANIM właściciel
#: potwierdzi wysyłkę — i mówi, czym się autoryzować zamiast tego.
_BEZ_DANYCH_AUTORYZUJACYCH = (
    "Dane autoryzujące (NIP + przychód z zeznania PIT) nie istnieją dla "
    "podmiotu innego niż osoba fizyczna — spółka PIT-u nie składa. Zostaje "
    "token e-Urzędu Skarbowego albo podpis kwalifikowany / pieczęć "
    "elektroniczna poza programem."
)


class PotwierdzenieWysylkiJPKDialog(OknoPotwierdzenia):
    def __init__(
        self,
        okres: str,
        dane: DaneOkresuJPK,
        srodowisko: str,
        parent=None,
        *,
        #: `Konfiguracja.forma_prawna` podmiotu, BEZ wartości domyślnej —
        #: ten sam powód, dla którego nie ma jej sama właściwość:
        #: domyślnik zamieniłby tożsamość podmiotu w założenie, a
        #: tutaj to założenie decydowałoby, czy okno pokaże tryb
        #: autoryzacji, który dla tego podmiotu nie istnieje.
        forma_prawna: str,
    ) -> None:
        skutki = (
            f"Okres: {okres}\n"
            f"Podatek należny (P_38): {formatuj_kwote(dane.p_38_podatek_nalezny)} zł\n"
            f"Podatek naliczony (P_48): {formatuj_kwote(dane.p_48_podatek_naliczony)} zł"
        )
        if dane.p_51_do_zaplaty:
            skutki += f"\nDo zapłaty (P_51): {formatuj_kwote(dane.p_51_do_zaplaty)} zł"
        if dane.p_62_do_przeniesienia:
            skutki += (
                f"\nNadwyżka do przeniesienia (P_62): "
                f"{formatuj_kwote(dane.p_62_do_przeniesienia)} zł"
            )
        skutki += f"\nŚrodowisko: {srodowisko.upper()}"
        skutki += "\nWysyłka do e-bramki JPK_VAT jest NIEODWRACALNA — idzie do urzędu."
        super().__init__(
            parent,
            "Potwierdź wysyłkę JPK_V7M do e-bramki",
            skutki=skutki,
            napis_potwierdzenia="Wyślij JPK_V7M",
        )

        # Tryb, którego bramka i tak odmówi, w ogóle nie wchodzi na listę
        # — wyszarzona pozycja mówiłaby „to jest możliwe, tylko nie
        # teraz", a tu nie jest możliwe nigdy.
        osoba_fizyczna = forma_prawna == "jdg"
        self._combo_tryb = QComboBox()
        for kod, opis in _TRYBY_AUTORYZACJI:
            if kod == "dane_autoryzujace" and not osoba_fizyczna:
                continue
            self._combo_tryb.addItem(opis, kod)
        formularz = QFormLayout()
        formularz.addRow("Tryb autoryzacji:", self._combo_tryb)
        # Wstawione MIĘDZY banner a rozpychacz/rząd przycisków —
        # `OknoPotwierdzenia.__init__` układa je w tej kolejności:
        # nagłówek(0), podtytuł(1), banner(2), rozpychacz(3), przyciski(4).
        wstaw_od = 3
        self.uklad.insertLayout(wstaw_od, formularz)
        wstaw_od += 1
        if not osoba_fizyczna:
            etykieta_bez_danych = QLabel(_BEZ_DANYCH_AUTORYZUJACYCH)
            etykieta_bez_danych.setObjectName("jpk_potwierdzenie_bez_danych_autoryzujacych")
            etykieta_bez_danych.setWordWrap(True)
            self.uklad.insertWidget(wstaw_od, etykieta_bez_danych)

    def tryb_autoryzacji(self) -> str:
        return self._combo_tryb.currentData()


class PodgladJPKDialog(QDialog):
    """Czytelny podgląd z `jpk.podglad` (JPK_V7M albo UPO) w oknie z
    czcionką o stałej szerokości: kolumny P_ i K_ są tylko czytelne, gdy
    kwoty się wyrównują. Treść pochodzi gotowa z wątku roboczego
    (`PodgladJPK.tekst()`/`PodgladUPO.tekst()`) — dialog niczego nie
    czyta z XML i niczego nie liczy."""

    def __init__(self, tytul: str, tekst: str, *, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self.setModal(True)
        self.resize(780, 560)
        uklad = QVBoxLayout(self)
        pole = QPlainTextEdit()
        # Atrybut pod testy (offscreen czyta `toPlainText()` zamiast
        # pokazywać modalne okno) i pod ewentualne zaznaczanie treści.
        self._pole = pole
        pole.setPlainText(tekst)
        pole.setReadOnly(True)
        czcionka = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        pole.setFont(czcionka)
        uklad.addWidget(pole)
        przycisk = QPushButton("Zamknij")
        przycisk.setDefault(True)
        przycisk.clicked.connect(self.accept)
        uklad.addWidget(przycisk, 0, Qt.AlignmentFlag.AlignRight)
