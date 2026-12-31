"""The picture model picks a device that works on any Windows PC."""
from unittest import TestCase, main

import engine  # noqa: F401  (puts the bundled libraries on the path)
import mobileclip as mc


class DeviceTests(TestCase):
    def test_graphics_chip_when_present_else_cpu(self):
        self.assertEqual(mc.best_device(['DmlExecutionProvider', 'CPUExecutionProvider']), 'DmlExecutionProvider')
        self.assertEqual(mc.best_device(['CPUExecutionProvider']), 'CPUExecutionProvider')


if __name__ == '__main__':
    main()
