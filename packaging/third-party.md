# NewAI Desktop — third-party components

This app dynamically loads Qt for Python (PySide6 and Shiboken) and the Qt
libraries from the official 6.10.1 wheels. NewAI uses the LGPL-3.0 option for
these components. The LGPL and GPL texts are included in this directory.
Qt also bundles third-party components; see the versioned Qt notices and
corresponding sources:

- [Qt for Python source, v6.10.1](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.10.1)
- [Qt source archives, 6.10.1](https://download.qt.io/archive/qt/6.10/6.10.1/single/)
- [Qt third-party notices](https://doc.qt.io/qt-6/licenses-used-in-qt.html), including [Qt Multimedia and FFmpeg](https://doc.qt.io/qt-6/qtmultimedia-attribution-ffmpeg.html)

Other Python package license files found in the bundled distributions are copied
alongside this notice. The Python and Node command-line tools, model weights,
and inference dependencies are prepared separately; they are not in this app
package. For build instructions and the editable NewAI source, see the NewAI PR
or repository containing this version.
