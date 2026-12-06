"""Avisos del escritorio al terminar algo largo."""
import time
from types import SimpleNamespace as NS

from hangar import jobs, notify, openstack_ui


def wait_for(job):
    for _ in range(200):
        if job.status != "running":
            return
        time.sleep(0.01)


def test_slow_jobs_notify_and_quick_ones_do_not(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda title, body="", error=False: sent.append((title, body, error)))
    monkeypatch.setattr(jobs, "NOTIFY_AFTER", 0)
    wait_for(jobs.submit("openstack", "Crear instancia «web»", lambda log: log("Listo.") or "id"))
    def broken(log):
        raise jobs.DriverError("sin cuota")
    wait_for(jobs.submit("openstack", "Crear instancia «otra»", broken))
    time.sleep(0.05)
    assert ("Hecho: Crear instancia «web»", "Listo.", False) in sent
    assert ("Falló: Crear instancia «otra»", "sin cuota", True) in sent
    monkeypatch.setattr(jobs, "NOTIFY_AFTER", 60)
    sent.clear()
    wait_for(jobs.submit("kvm", "Rápida", lambda log: "id"))
    time.sleep(0.05)
    assert sent == []


def test_watch_tells_when_the_volume_is_ready(monkeypatch):
    sent, statuses = [], iter(["creating", "creating", "available"])
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(notify, "WATCH_EVERY", 0)
    monkeypatch.setattr(notify, "send", lambda title, body="", error=False: sent.append((title, error)))
    cloud = NS(block_storage=NS(get_volume=lambda vid: NS(status=next(statuses), size=5)))
    openstack_ui._watch_volume(NS(invalidate=lambda: None), cloud, "v1", "datos", "creado")
    for _ in range(100):
        if sent:
            break
        time.sleep(0.01)
    assert sent == [("Volumen «datos» listo: creado (5 GB, available)", False)]


def test_send_does_nothing_when_switched_off(monkeypatch):
    monkeypatch.setenv("HANGAR_NOTIFY", "0")
    called = []
    monkeypatch.setattr(notify.subprocess, "Popen", lambda *a, **k: called.append(a))
    notify.send("hola")
    assert called == [] and not notify.enabled()
