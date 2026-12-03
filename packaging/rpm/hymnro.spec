Name:           hymnro-linux-launcher
Version:        %{hymnro_version}
Release:        1
Summary:        Linux launcher for HymnRO
License:        Apache-2.0
URL:            https://github.com/vavedev/hymnro-linux-launcher
BuildArch:      x86_64
Requires:       python3 >= 3.12
Requires:       python3-pyqt6 >= 6.6
AutoReqProv:    no

%global __os_install_post %{nil}

%description
Installs and manages the compatibility environment and launches the
official HymnRO patcher. Game files are not included.

%install
mkdir -p %{buildroot}
cp -a %{_sourcedir}/payload/. %{buildroot}/

%files
%license /usr/share/doc/hymnro-linux-launcher/copyright
/usr/bin/hymnro-linux-launcher
/usr/lib/hymnro
/usr/share/applications/io.github.vavedev.HymnRO.desktop
/usr/share/icons/hicolor/scalable/apps/hymnro.svg
