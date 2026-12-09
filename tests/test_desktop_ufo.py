from pathlib import Path
import unittest
from unittest.mock import patch

from desktop_pet import desktop_ufo as ufo


class DesktopUfoTests(unittest.TestCase):
    def setUp(self):
        self.calculator = ufo._Application("计算器", Path(r"C:\Windows\System32\calc.exe"))
        self.editor = ufo._Application("文本编辑器", Path(r"C:\Program Files\Example\editor.exe"))
        self.apps = {"calculator": self.calculator, "app_editor": self.editor}
        for name, result in (("_builtins", {"calculator": self.calculator}), ("_catalog", self.apps)):
            handle = patch.object(ufo, name, return_value=result)
            handle.start()
            self.addCleanup(handle.stop)

    def test_default_and_configurable_modes_expose_only_names(self):
        self.assertEqual(ufo.available_apps({}), {"calculator": "计算器"})
        allowlist = {"desktop": {"launch_mode": "allowlist", "allowed_apps": ["app_editor", "missing", {}]}}
        self.assertEqual(ufo.available_apps(allowlist), {"app_editor": "文本编辑器"})
        self.assertEqual(ufo.available_apps({"desktop": {"launch_mode": "all"}}), ufo.app_catalog())
        self.assertEqual(ufo.available_apps({"desktop": {"launch_mode": "invalid"}}), {})
        self.assertEqual(ufo.available_apps({"desktop": {"launch_mode": "allowlist", "allowed_apps": "app_editor"}}), {})

    def test_launches_trusted_executable_only_without_shell_args_or_pet_credentials(self):
        with patch.object(ufo, "_local_executable", return_value=self.calculator.executable) as resolve, \
                patch.object(ufo.subprocess, "Popen") as launch, \
                patch.dict(ufo.os.environ, {"OPENAI_API_KEY": "sample", "DEEPSEEK_API_KEY": "sample",
                                            "DESKTOP_PET_QQ_TOKEN": "sample", "KEEP_THIS": "sample"}, clear=True):
            self.assertTrue(ufo.launch_allowed_app({}, "calculator"))
            resolve.assert_called_once_with(str(self.calculator.executable))
            launch.assert_called_once_with([str(self.calculator.executable)], cwd=self.calculator.executable.parent,
                                           env={"KEEP_THIS": "sample"}, shell=False)

    def test_rejects_unapproved_commands_and_paths(self):
        with patch.object(ufo, "_local_executable") as resolve, patch.object(ufo.subprocess, "Popen") as launch:
            for app_id in ("app_editor", "calculator /help", "calc.exe", r"C:\Windows\System32\calc.exe", {}):
                with self.subTest(app_id=app_id):
                    self.assertFalse(ufo.launch_allowed_app({}, app_id))
            resolve.assert_not_called()
            launch.assert_not_called()

    def test_rechecks_stale_executable_and_reports_os_failure(self):
        with patch.object(ufo, "_local_executable", return_value=None), patch.object(ufo.subprocess, "Popen") as launch:
            self.assertFalse(ufo.launch_allowed_app({}, "calculator"))
            launch.assert_not_called()
        with patch.object(ufo, "_local_executable", return_value=self.calculator.executable), \
                patch.object(ufo.subprocess, "Popen", side_effect=OSError):
            self.assertFalse(ufo.launch_allowed_app({}, "calculator"))

    def test_excludes_argument_wrappers_and_uninstallers_from_catalog(self):
        with patch.object(ufo, "_local_path") as resolve:
            for filename in ("cmd.exe", "powershell_ise.exe", "python3.14.exe", "unins000.exe", "update.ps1"):
                self.assertIsNone(ufo._local_executable(filename))
            resolve.assert_not_called()

    def test_packaged_application_can_only_be_activated_via_its_catalog_id(self):
        paint = "Microsoft.Paint_8wekyb3d8bbwe!App"
        self.apps["paint"] = ufo._Application("画图", package_id=paint)
        with patch.object(ufo, "_activate_registered_app", return_value=True) as activate, \
                patch.object(ufo.subprocess, "Popen") as launch:
            self.assertFalse(ufo.launch_allowed_app({}, "paint"))
            self.assertFalse(ufo.launch_allowed_app({"desktop": {"launch_mode": "all"}}, paint))
            self.assertTrue(ufo.launch_allowed_app({"desktop": {"launch_mode": "all"}}, "paint"))
            activate.assert_called_once_with(paint)
            launch.assert_not_called()
        self.assertEqual(ufo._package_family(paint), "microsoft.paint")
        self.assertEqual(ufo._package_family("Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"), "")
        self.assertEqual(ufo._package_family(f"shell:AppsFolder\\{paint}"), "")
