from .base import (DeletePlan, Disk, Driver, DriverError, Interface, Machine, Snapshot, Usage,
                   User)
from .docker_driver import DockerDriver
from .kvm import KvmDriver
from .lxc import LxcDriver
from . import openstack_driver

_drivers: list[Driver] = [KvmDriver(), LxcDriver(), DockerDriver()]
# OpenStack solo aparece si hay openstacksdk y una nube en clouds.yaml
if openstack_driver.available():
    _drivers.append(openstack_driver.OpenStackDriver())
DRIVERS: dict[str, Driver] = {d.kind: d for d in _drivers}

__all__ = ["DRIVERS", "DeletePlan", "Driver", "DriverError", "Interface", "Machine", "Snapshot", "Usage", "User", "Disk"]
