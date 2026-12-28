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
from eliczydlo.jpk.dane import ZWROTY_NADWYZKI, DaneOkresuJPK

#: (kod, etykieta) — tryby `jpk.bramka.TrybAutoryzacji`. Na dziś jeden:
#: dane autoryzujące osoby fizycznej.
#:
#: Zastrzeżenie „osoba fizyczna" nie jest ozdobnikiem etykiety, tylko
#: przepisaniem bramki, która już istnieje:
#: `jpk.bramka.sprawdz_tryb_autoryzacji` ODMAWIA tego trybu podmiotowi innemu niż JDG,
#: bo dane autoryzujące są danymi z PIT-u konkretnego człowieka, a spółka
#: PIT-u nie składa. Pozycja zostaje na liście także dla spółki, żeby
#: potwierdzenie mówiło prawdę o tym, co zostanie wysłane — odmowa
#: przychodzi z usługi PRZED wierszem próby, więc nic nie wychodzi.
_TRYBY_AUTORYZACJI: tuple[tuple[str, str], ...] = (
    (
        "dane_autoryzujace",
        "dane autoryzujące (NIP + dane z PIT — tylko osoba fizyczna)",
    ),
)

#: Zdanie pod listą trybów, gdy podmiot NIE jest osobą fizyczną. Mówi to
#: samo, co odmowa `sprawdz_tryb_autoryzacji`, tylko ZANIM właściciel
#: potwierdzi wysyłkę — i mówi, czym się autoryzować zamiast tego.
_BEZ_DANYCH_AUTORYZUJACYCH = (
    "Dane autoryzujące (NIP + dane z PIT) nie istnieją dla podmiotu innego "
    "niż osoba fizyczna — spółka PIT-u nie składa. Autoryzacja spółki to "
    "podpis kwalifikowany albo pieczęć elektroniczna nad plikiem metadanych "
    "poza programem; wysyłka z okna zostanie odmówiona."
)


def _uwaga_bramki_testowej(rodzaj: str) -> str:
    """Zdanie przed wysyłką na bramkę testową. Czas przyszły: wysyłka dopiero pójdzie, a napis po wysyłce
    mówi o wyniku (`uslugi.jpk.UWAGA_SRODOWISKO_TEST`). Nazwa pliku idzie z metody okresu, nie z domyślnika."""
    return (
        "Środowisko TEST, bez mocy złożenia: wysyłka pójdzie na bramkę testową MF "
        f"i nie będzie złożeniem deklaracji {rodzaj}."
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
        #: Rodzaj pliku w treści potwierdzenia: JPK_V7M albo JPK_V7K
        #: (podatnik kwartalny, art. 99 ust. 2 ustawy o VAT). `DaneOkresuJPK`
        #: są w obu przypadkach tym samym typem, więc rodzaj nie wynika z
        #: `dane` — przychodzi od wołającego, który zna metodę podatnika. BEZ wartości domyślnej: domyślnik
        #: nazwałby plik kwartalnika jako miesięczny (ten sam powód co `forma_prawna`).
        rodzaj: str,
        #: Czy plik NIESIE deklarację (P_38/P_48/P_51/P_62). Zawsze prawda
        #: dla V7M; dla V7K prawda tylko za miesiąc 3 kwartału — plik za
        #: miesiące 1 i 2 kwartału ma samą ewidencję (art. 99 ust. 2
        #: ustawy o VAT), więc kwot deklaracji w nim NIE MA (NULL w
        #: `jpk_v7k_deklaracja`), a pokazanie kwot kwartału byłoby
        #: fałszywym twierdzeniem o treści tego pliku. `False` zmienia
        #: treść potwierdzenia na zdanie o pliku z samą ewidencją.
        z_deklaracja: bool = True,
        #: SHA-256 bajtów pliku, które pójdą do bramki. Pokazujemy pierwsze 12 znaków; pusty napis to brak wiersza.
        skrot: str = "",
    ) -> None:
        skutki = f"Okres: {okres}\n"
        if dane.cel_zlozenia == 2:
            # CelZlozenia 2 to korekta pliku złożonego wcześniej za ten okres: urząd zastępuje nim tamten
            # plik, więc to ma być widoczne przed kliknięciem, a nie dopiero w UPO.
            skutki += "To jest KOREKTA (CelZlozenia 2): plik zastąpi wcześniej złożony za ten okres.\n"
        if z_deklaracja:
            skutki += (
                f"Podatek należny (P_38): {formatuj_kwote(dane.p_38_podatek_nalezny)} zł\n"
                f"Podatek naliczony (P_48): {formatuj_kwote(dane.p_48_podatek_naliczony)} zł"
            )
            # P_51 jest w pliku z deklaracją także wtedy, gdy wynosi zero, więc potwierdzenie pokazuje go zawsze.
            skutki += f"\nDo zapłaty (P_51): {formatuj_kwote(dane.p_51_do_zaplaty)} zł"
            if dane.zwrot_termin is not None and dane.p_54_zwrot:
                # Nadwyżka zwracana idzie w P_54, a P_62 zostaje zerem. Pokazanie P_62 obok
                # byłoby zdaniem o treści pliku, której nie ma (C119#1).
                skutki += (
                    f"\nZwrot nadwyżki (P_54): {formatuj_kwote(dane.p_54_zwrot)} zł, "
                    f"wskazany w polu {ZWROTY_NADWYZKI[dane.zwrot_termin]}"
                )
            elif dane.p_62_do_przeniesienia:
                skutki += (
                    f"\nNadwyżka do przeniesienia (P_62): "
                    f"{formatuj_kwote(dane.p_62_do_przeniesienia)} zł"
                )
        else:
            skutki += (
                "Plik za ten okres NIE zawiera deklaracji kwartalnej — niesie tylko "
                "ewidencję sprzedaży i zakupów miesiąca (art. 99 ust. 2 ustawy o VAT). "
                "Deklaracja kwartalna z kwotami P_38/P_48/P_51 pójdzie w pliku za "
                "ostatni miesiąc kwartału."
            )
        if rodzaj not in ("JPK_V7M", "JPK_V7K"):
            raise ValueError(f"Nieznany rodzaj pliku JPK: {rodzaj!r}")
        if skrot:
            skutki += f"\nSkrót SHA-256 pliku (pierwsze 12 znaków): {skrot[:12]}"
        skutki += f"\nŚrodowisko: {srodowisko.upper()}"
        if srodowisko == "test":
            skutki += f"\n{_uwaga_bramki_testowej(rodzaj)}"
        else:
            skutki += "\nWysyłka do e-bramki JPK_VAT jest NIEODWRACALNA — idzie do urzędu."
        super().__init__(
            parent,
            f"Potwierdź wysyłkę {rodzaj} do e-bramki",
            skutki=skutki,
            napis_potwierdzenia=f"Wyślij {rodzaj}",
        )

        # Tryb jest na liście dla OBIE form prawnych: potwierdzenie ma
        # mówić prawdę o tym, co zostanie wysłane. Dla spółki ten sam wybór
        # kończy się odmową usługi PRZED wierszem próby (nic nie wychodzi),
        # a zdanie pod listą tłumaczy, czym spółka autoryzuje się zamiast
        # danych autoryzujących.
        osoba_fizyczna = forma_prawna == "jdg"
        # Domyślnie tryb jedynej pozycji listy: pusty napis nie wolno wysłać do usługi.
        self._zapisany_tryb = _TRYBY_AUTORYZACJI[0][0]
        self._combo_tryb = QComboBox()
        for kod, opis in _TRYBY_AUTORYZACJI:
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

    def accept(self) -> None:
        # Wybór zapisany przed zamknięciem: `exec` usuwa okno, a wołający czyta tryb po nim.
        self._zapisany_tryb = self._combo_tryb.currentData()
        super().accept()

    def tryb_autoryzacji(self) -> str:
        return self._zapisany_tryb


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
