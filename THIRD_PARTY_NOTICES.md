# Licensing and third-party notices

Copyright © 2026 Daniel Hedman. The independently written Abovetop Fan Controller code and documentation are available under the GNU General Public License, version 3 or (at your option) any later version (`GPL-3.0-or-later`). The full GPLv3 text is in [LICENSE](LICENSE).

## Runtime components

The application imports libraries supplied by the user's Python environment or operating system. Upstream wheels may themselves carry native libraries and additional notices. Anyone redistributing those wheels or producing a standalone bundle should retain the notices shipped with the versions they distribute.

| Component | Role and terms | Upstream source |
| --- | --- | --- |
| CPython and its standard library | Python runtime, PSF License Version 2, with historical and component-specific notices in Python's license file. | [Python license and history](https://docs.python.org/3/license.html) |
| cython-hidapi (Python distribution `hidapi`, imports `hidraw` or `hid`) | Python HID binding. Choice of GPLv3, a three-clause BSD license or the binding's original permissive license. | [Binding license choices](https://github.com/trezor/cython-hidapi/blob/master/LICENSE.txt) |
| HIDAPI | Native HID library. Choice of GPLv3, a three-clause BSD license or HIDAPI's original permissive license. | [HIDAPI license choices](https://github.com/libusb/hidapi/blob/master/LICENSE.txt) |
| PyUSB | Optional Python USB backend, BSD-3-Clause. | [PyUSB license](https://github.com/pyusb/pyusb/blob/master/LICENSE) |
| libusb-1.0 | Native USB library used by the PyUSB backend, LGPL-2.1-or-later. | [libusb source license](https://github.com/libusb/libusb/blob/master/libusb/core.c) |
| PySide6 and Shiboken6 | Optional GUI bindings and binding runtime. The Python packages declare LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. Qt also offers commercial licensing. The native Qt modules have their own terms. | [Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html), [PySide6](https://pypi.org/project/PySide6/), [Shiboken6](https://pypi.org/project/shiboken6/) |
| Qt Core, Gui, Widgets and Test | GUI toolkit and Qt test helpers. Qt Base library sources offer LGPL-3.0-only, GPL-2.0-only, GPL-3.0-only or commercial terms. Individual third-party components have their own notices. | [Qt Base source license](https://github.com/qt/qtbase/blob/dev/src/corelib/kernel/qobject.cpp), [Qt licensing](https://doc.qt.io/qt-6/licensing.html) |
| Qt Charts | The interactive editor uses the Qt Charts library. Its open-source license is GPL-3.0-only. A commercial option is also available. | [Qt Charts licensing](https://doc.qt.io/qt-6/qtcharts-index.html#licenses), [QChart source license](https://github.com/qt/qtcharts/blob/dev/src/charts/qchart.cpp) |

Qt Charts is the reason this project uses the GPL for the GUI as well as the core. GPL version 3 is the common version available for a distribution combining this project's code with the open-source Qt Charts library. The project's “or later” grant applies to the project's own work.

## Development and packaging

The following tools run independently during development, testing or packaging.

| Tool | License | Upstream source |
| --- | --- | --- |
| pytest | MIT | [pytest license](https://github.com/pytest-dev/pytest/blob/main/LICENSE) |
| setuptools | MIT | [setuptools license](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| wheel | MIT | [wheel license](https://github.com/pypa/wheel/blob/main/LICENSE.txt) |
| pip | MIT, with separate notices for vendored tools | [pip license](https://github.com/pypa/pip/blob/main/LICENSE.txt) |
| build | MIT | [build license](https://github.com/pypa/build/blob/main/LICENSE) |
| twine | Apache-2.0 | [twine license](https://github.com/pypa/twine/blob/main/LICENSE) |
| packaging | Apache-2.0 OR BSD-2-Clause | [packaging licenses](https://github.com/pypa/packaging/blob/main/LICENSE) |
| actions/checkout and actions/setup-python | MIT. These actions run in GitHub CI. | [checkout license](https://github.com/actions/checkout/blob/3d3c42e5aac5ba805825da76410c181273ba90b1/LICENSE), [setup-python license](https://github.com/actions/setup-python/blob/6d4fd22b20465ccc0f7354476588e8df7c9ca0e0/LICENSE) |

## Assets and hardware

The application requests icons by name from the desktop theme and can use a standard Qt icon. The documentation screenshot depicts the independently written interface running with synthetic data. Resources from the original Windows application are excluded from the distribution. Product and manufacturer names identify compatible hardware and belong to their respective owners.
