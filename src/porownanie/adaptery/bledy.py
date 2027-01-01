"""Wyjątki i pola wspólne dla adapterów obu stron. Moduł nie importuje żadnego silnika, bo czyta go też strona nowa."""

# Pola przykładu, które zna stary program (zapis czynności albo umowa S24 liczona skrzynką). Pozostałe pola przykładu
# stary pomija, a przebieg wypisuje je w raporcie.
POLA_STAREGO_PROGRAMU = frozenset({"rodzaj", "wartosc", "pozyczkodawca", "forma_umowy", "oplaty"})


class BrakFunkcji(Exception):
    """Stary program nie ma tej czynności. Porównanie zapisuje wynik jako `BRAK_FUNKCJI`, nie jako błąd."""
