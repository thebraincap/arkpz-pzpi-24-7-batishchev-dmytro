"""Рівень абстракції обладнання (HAL): реальний Raspberry Pi або симулятор."""
from deskpick_iot.hal.base import CameraFrame, Hardware


def create_hardware(backend: str, **kwargs) -> Hardware:
    """Створює реалізацію HAL за назвою (sim або rpi)."""
    if backend == "sim":
        from deskpick_iot.hal.sim import SimulatedHardware
        return SimulatedHardware(**kwargs)
    if backend == "rpi":
        from deskpick_iot.hal.rpi import RaspberryPiHardware
        return RaspberryPiHardware(**kwargs)
    raise ValueError(f"unknown hardware backend {backend}")


__all__ = ["CameraFrame", "Hardware", "create_hardware"]
