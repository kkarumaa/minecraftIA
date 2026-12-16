"""Entrée des serveurs ``json`` et ``mcp`` : boucle à un seul fil avec sous-mission asynchrone (E8.5 lot 2).

Sans sous-mission, les lignes d'entrée sont lues et servies une à une, comme avant, dans le fil principal. Dès qu'une
sous-mission est en cours, **un fil lecteur** (``LineSource``) ne fait que mettre les lignes dans une file ; le fil
principal alterne **une requête servie puis un pas borné du but** (``ManagedSession.run_sub_mission_step``). Moteur,
lecteur d'écran et mémoire ne sont donc jamais touchés par deux fils. Le fil lecteur ne démarre qu'à la première
sous-mission : une entrée qui n'en lance jamais n'a aucun fil, et une source paresseuse (tests) garde son rythme.
"""

from __future__ import annotations

import queue
import threading

EOF = object()  # fin de l'entrée


class _Failure:
    def __init__(self, error):
        self.error = error


class LineSource:
    """Lignes d'entrée. ``get(timeout)`` : ``None`` (``timeout`` donné et rien à lire), ``EOF`` ou une ligne.
    ``timeout``
    ``None`` bloque jusqu'à une ligne ; ``0`` ne bloque pas. Le fil lecteur est lancé à la première lecture avec délai
    (jamais auparavant) ; il ne touche à rien d'autre que la file."""

    def __init__(self, source):
        self._iterator = iter(source)
        self._queue = None
        self._done = False

    def _start(self):
        self._queue = queue.Queue()
        threading.Thread(target=self._read, name="minecraftia-input", daemon=True).start()

    def _read(self):
        try:
            for line in self._iterator:
                self._queue.put(line)
        except BaseException as error:  # source en erreur : rendue au fil principal, qui la lève comme avant
            self._queue.put(_Failure(error))
        finally:
            self._queue.put(EOF)

    def get(self, timeout=None):
        if self._done:
            return EOF
        if self._queue is None:
            if timeout is None:
                line = next(self._iterator, EOF)
                self._done = line is EOF
                return line
            self._start()
        try:
            if timeout is None:
                item = self._queue.get()
            elif timeout == 0:
                item = self._queue.get_nowait()
            else:
                item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is EOF:
            self._done = True
        elif isinstance(item, _Failure):
            raise item.error
        return item

    def __iter__(self):
        return self

    def __next__(self):
        line = self.get(None)
        if line is EOF:
            raise StopIteration
        return line


def request_lines(source, managed=None):
    """Lignes à servir, avec, entre elles, les pas de la sous-mission en cours : une requête, puis un pas ; sans
    requête en attente, des pas. Sans ``managed`` doté de buts (simulation, Forge, mémoire absente), ``source`` est
    simplement itérée. La fin de l'entrée met fin à la boucle ; l'appelant arrête alors la sous-mission restante."""
    if getattr(managed, "goal_env_factory", None) is None or not hasattr(managed, "run_sub_mission_step"):
        yield from source
        return
    feed = source if hasattr(source, "get") else LineSource(source)
    while True:
        line = feed.get(0 if managed.busy() else None)
        if line is None:  # aucune requête en attente : la sous-mission avance
            managed.run_sub_mission_step()
            continue
        if line is EOF:
            return
        yield line
        if managed.busy():
            managed.run_sub_mission_step()


__all__ = ["EOF", "LineSource", "request_lines"]
