import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import hymnro_distro as d


def family(text):
    return d.detect_family(d.parse_os_release(text))


class DetectionTests(unittest.TestCase):
    def test_known_families(self):
        cases = {
            'ID=ubuntu\nID_LIKE=debian': "debian",
            'ID=pop\nID_LIKE="ubuntu debian"': "debian",
            'ID=arch': "arch",
            'ID=cachyos\nID_LIKE=arch': "arch",
            'ID=omarchy\nID_LIKE=arch': "arch",
            'ID=fedora': "fedora",
            'ID=nobara\nID_LIKE="rhel centos fedora"': "fedora",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(family(text), expected)

    def test_derivatives_are_detected_by_id_like(self):
        cases = {
            'ID=linuxmint\nID_LIKE="ubuntu debian"': "debian",
            'ID=manjaro\nID_LIKE=arch': "arch",
            'ID=other\nID_LIKE="unknown FEDORA"': "fedora",
            'ID=other\nID_LIKE="arch debian"': "arch",
            'ID=other\nID_LIKE="debian arch"': "debian",
            'ID=ubuntu\nID_LIKE=arch': "debian",
            'ID=opensuse-tumbleweed\nID_LIKE="suse opensuse"': None,
            'ID=unknown': None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(family(text), expected)

    def test_unknown_distro_is_reported_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "os-release")
            path.write_text('PRETTY_NAME="NixOS 25.05"\nID=nixos\n')
            with self.assertRaisesRegex(d.UnsupportedDistro, "NixOS 25.05 is not supported"):
                d.detect_distro(path)

    def test_omarchy_uses_arch_package_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "os-release")
            path.write_text('NAME="Omarchy"\nID=omarchy\nID_LIKE=arch\n')
            distro = d.detect_distro(path)
        plan = d.package_plan(distro, ["amd"])
        self.assertEqual(distro.family, "arch")
        self.assertIn("lib32-glibc", plan["lib32"])
        self.assertEqual(plan["gpu32"], ["lib32-vulkan-radeon"])
        self.assertEqual(d.install_command(distro, plan["base"])[:4],
                         ["pacman", "-S", "--needed", "--noconfirm"])


class PackageTests(unittest.TestCase):
    def test_gpu_vendor_selects_only_matching_32bit_drivers(self):
        arch = d.DISTROS["arch"]
        self.assertEqual(d.package_plan(arch, ["amd"])["gpu32"], ["lib32-vulkan-radeon"])
        self.assertEqual(
            d.package_plan(arch, ["intel", "nvidia"])["gpu32"],
            ["lib32-vulkan-intel", "lib32-nvidia-utils"],
        )

    def test_install_commands_are_non_interactive(self):
        expected = {
            "debian": ["apt-get", "install", "-y"],
            "arch": ["pacman", "-S", "--needed", "--noconfirm"],
            "fedora": ["dnf", "install", "-y"],
        }
        for key, prefix in expected.items():
            with self.subTest(key=key):
                command = d.install_command(d.DISTROS[key], ["one", "two"])
                self.assertEqual(command[: len(prefix)], prefix)
                self.assertEqual(command[-2:], ["one", "two"])

    def test_missing_packages_keep_order(self):
        arch = d.DISTROS["arch"]
        self.assertEqual(d.missing_packages(arch, ["a", "b", "c"], lambda p: p == "b"), ["a", "c"])

    def test_debian_status_must_be_fully_installed(self):
        debian = d.DISTROS["debian"]
        outputs = {"good": "install ok installed", "removed": "deinstall ok config-files"}

        def run(command, **_kwargs):
            if command[-1] in outputs:
                return SimpleNamespace(returncode=0, stdout=outputs[command[-1]])
            return SimpleNamespace(returncode=1, stdout="")

        check = d.installed_checker(debian, run)
        self.assertTrue(check("good"))
        self.assertFalse(check("removed"))
        self.assertFalse(check("absent"))

    def test_lib32_directory_matches_distribution_layout(self):
        self.assertEqual(d.lib32_dir(d.DISTROS["arch"], lambda p: p == "/usr/lib32"), "/usr/lib32")
        self.assertEqual(
            d.lib32_dir(d.DISTROS["debian"], lambda p: p == "/usr/lib/i386-linux-gnu"),
            "/usr/lib/i386-linux-gnu",
        )
        self.assertIsNone(d.lib32_dir(d.DISTROS["arch"], lambda _p: False))


class SystemStateTests(unittest.TestCase):
    def test_arch_multilib_must_be_an_uncommented_section(self):
        arch = d.DISTROS["arch"]
        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory, "pacman.conf")
            conf.write_text("[core]\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n")
            self.assertFalse(d.multilib_enabled(arch, conf))
            conf.write_text("[core]\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n")
            self.assertTrue(d.multilib_enabled(arch, conf))
        self.assertTrue(d.multilib_enabled(d.DISTROS["fedora"], "/missing"))

    def test_gpu_vendor_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            for card, vendor in (("card0", "0x10de"), ("card1", "0x1002"), ("card2", "0x10de")):
                path = Path(directory, card, "device")
                path.mkdir(parents=True)
                (path / "vendor").write_text(vendor + "\n")
            self.assertEqual(d.gpu_vendors(directory), ["nvidia", "amd"])

    def test_privilege_method_prefers_terminal_then_desktop_dialog(self):
        self.assertEqual(d.privilege_method(True, False, lambda _n: None), "sudo")
        self.assertEqual(d.privilege_method(False, False, lambda _n: "/usr/bin/pkexec"), "pkexec")
        self.assertIsNone(d.privilege_method(False, False, lambda _n: None))


if __name__ == "__main__":
    unittest.main()
