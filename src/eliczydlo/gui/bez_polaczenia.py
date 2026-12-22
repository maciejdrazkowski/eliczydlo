"""Ekran z danymi serwera w oknie, które nie ma połączenia z serwerem.

Kilka ekranów Centrum systemu (Podmioty, Ustawienia firmy, Backup,
Diagnostyka) czyta dane, które w trybie zdalnym są tylko na serwerze
(`klienci.zdalne.ODCZYTY_SERWERA`); kopia ksiąg ich nie ma. Bez połączenia
taki odczyt kończy się `OknoError`. O samym braku połączenia
mówi jeden komunikat, pasek kopii nad ekranem („Bez połączenia, tylko do
odczytu: …”); ekran nie dokłada do niego okna błędu, tylko pokazuje nad
treścią stały banner „Wymaga połączenia z serwerem”, który znika przy
pierwszym udanym odczycie.

Dotyczy wyłącznie odczytów danych ekranu. Zapis zlecony kliknięciem bez
połączenia dalej kończy się oknem błędu, bo odpowiada na czynność
użytkownika (np. `OknoError`, „Nic nie zostało wysłane”).
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from eliczydlo.bledy import OknoError
from eliczydlo.gui.powloka import STAN_WYMAGA_UWAGI, Banner

__all__ = ["BannerBezPolaczenia", "KOD_BRAK_POLACZENIA", "TYTUL_BEZ_POLACZENIA"]

TYTUL_BEZ_POLACZENIA = "Wymaga połączenia z serwerem"
#: Kod, jaki klient łącza niesie przy braku połączenia; inne błędy okna mają własne kody i zostają oknem błędu.
KOD_BRAK_POLACZENIA = "okno.brak_polaczenia"

_TRESC = "Te dane są tylko na serwerze, a okno pracuje bez połączenia, tylko do odczytu na zapisanej kopii."


class BannerBezPolaczenia(Banner):
    """Banner stanu „wymaga połączenia z serwerem”, ukryty do pierwszego
    odczytu, który padł na braku połączenia. `co_zrobic` to zdanie o tym,
    jak ten ekran wraca do danych po przywróceniu połączenia."""

    def __init__(self, co_zrobic: str, parent: QWidget | None = None) -> None:
        super().__init__(STAN_WYMAGA_UWAGI, TYTUL_BEZ_POLACZENIA, f"{_TRESC} {co_zrobic}", parent)
        self.hide()

    def pokaz_gdy_brak_polaczenia(self, wyjatek: BaseException) -> bool:
        """Pokazuje banner, gdy odczyt ekranu padł na braku połączenia z
        serwerem, i zwraca `True` (ekran nie pokazuje wtedy okna błędu).
        Inny wyjątek zostawia banner bez zmian i zwraca `False`."""
        if not isinstance(wyjatek, OknoError) or wyjatek.kod != KOD_BRAK_POLACZENIA:
            return False
        self.show()
        return True
