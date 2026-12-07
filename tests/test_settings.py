"""界面与配置之间的纯逻辑：表单映射、校验、命令拼装（全部由注册表驱动）。"""
import json
import os
import unittest
from unittest import mock

from signin import platforms
from signin.core import config
from signin.core.models import LoginState
from signin.services import settings


def _form(**over):
    form = settings.form_from_config(config.DEFAULTS)
    form.update(over)
    return form


class FormTest(unittest.TestCase):
    def test_form_covers_all_platforms(self):
        form = settings.form_from_config(config.DEFAULTS)
        for p in platforms.keys():
            self.assertIn(p, form['enabled'])
            self.assertIsInstance(form[p], dict)

    def test_toggle_platform_flips_only_one(self):
        form = settings.form_from_config(config.DEFAULTS)
        form['enabled'] = {p: False for p in platforms.keys()}
        self.assertTrue(settings.toggle_platform(form, 'qoder'))
        self.assertTrue(form['enabled']['qoder'])
        self.assertFalse(form['enabled']['trae'])
        self.assertFalse(settings.toggle_platform(form, 'qoder'))
        self.assertFalse(form['enabled']['qoder'])

    def test_form_reads_values(self):
        cfg = config.load(None)
        cfg['qoder']['base_url'] = 'https://example.test'
        cfg['trae']['token'] = 'tk-abc'
        form = settings.form_from_config(cfg)
        self.assertEqual(form['qoder']['base_url'], 'https://example.test')
        self.assertEqual(form['trae']['token'], 'tk-abc')

    def test_roundtrip_keeps_sections(self):
        cfg = config.load(None)
        cfg['trae']['token'] = 'tk'
        cfg['trae']['device_id'] = '123'
        back = settings.apply_form(cfg, settings.form_from_config(cfg))
        for p in platforms.keys():
            self.assertEqual(back[p]['enabled'], cfg[p]['enabled'])
            self.assertEqual(back[p].get('token'), cfg[p].get('token'))

    def test_apply_keeps_notify_and_runtime(self):
        cfg = config.load(None)
        cfg['notify'] = {'enabled': True, 'type': 'feishu', 'url': 'https://x/y'}
        form = settings.form_from_config(cfg)
        form['enabled']['qoder'] = True
        form['qoder']['token'] = 'pt-1'
        out = settings.apply_form(cfg, form)
        self.assertEqual(out['notify']['type'], 'feishu')
        self.assertEqual(out['notify']['url'], 'https://x/y')
        self.assertEqual(out['runtime']['retries'], cfg['runtime']['retries'])

    def test_apply_preserves_gui_click(self):
        cfg = config.load(None)
        cfg['trae']['gui_click'] = {'window': 'Trae CN', 'x_ratio': 0.5, 'y_ratio': 0.9}
        form = settings.form_from_config(cfg)
        out = settings.apply_form(cfg, form)
        self.assertEqual(out['trae']['gui_click']['window'], 'Trae CN')

    def test_apply_sets_enabled_and_strips_space(self):
        cfg = config.load(None)
        form = settings.form_from_config(cfg)
        form['enabled']['trae'] = True
        form['trae']['token'] = '  tk-1  '
        form['trae']['device_id'] = ' 42 '
        out = settings.apply_form(cfg, form)
        self.assertTrue(out['trae']['enabled'])
        self.assertEqual(out['trae']['token'], 'tk-1')
        self.assertEqual(out['trae']['device_id'], '42')

    def test_apply_uses_default_base_url_when_empty(self):
        cfg = config.load(None)
        form = settings.form_from_config(cfg)
        form['qoder']['base_url'] = ''
        out = settings.apply_form(cfg, form)
        self.assertEqual(out['qoder']['base_url'], 'https://gateway.qoder.com.cn')


class TimeTest(unittest.TestCase):
    def test_valid(self):
        for t in ('09:05', '00:00', '23:59', '10:10'):
            self.assertTrue(settings.validate_time(t), t)

    def test_invalid(self):
        for t in ('25:99', '9:05', '', 'abc', '24:00', '10:60'):
            self.assertFalse(settings.validate_time(t), t)


class ProblemsTest(unittest.TestCase):
    def setUp(self):
        self.qoder = mock.patch('signin.platforms.qoder.login_state',
                                return_value=LoginState(False, message='未登录'))
        self.workbuddy = mock.patch('signin.platforms.workbuddy.login_state',
                                    return_value=LoginState(False, message='未登录'))
        self.qoder.start()
        self.workbuddy.start()
        self.addCleanup(mock.patch.stopall)

    def test_enabled_but_not_logged_in(self):
        form = _form()
        form['enabled']['qoder'] = True
        problems = settings.problems(form)
        self.assertTrue(any('Qoder' in text for _, text in problems))

    def test_trae_gui_click_counts_as_configured(self):
        form = _form()
        form['enabled']['trae'] = True
        form['trae']['gui_fallback'] = True
        form['trae']['gui_click'] = {'window': 'Trae CN', 'x_ratio': 0.5, 'y_ratio': 0.9}
        problems = settings.problems(form)
        self.assertFalse(any('Trae' in text for _, text in problems))

    def test_complete_form_has_no_problem(self):
        form = _form()
        form['enabled'] = {k: False for k in platforms.keys()}
        form['enabled']['qoder'] = True
        form['enabled']['workbuddy'] = True
        form['enabled']['doubao'] = True
        for name in (self.qoder, self.workbuddy):
            mock.patch.stopall()
        with mock.patch('signin.platforms.qoder.login_state', return_value=LoginState(True)):
            with mock.patch('signin.platforms.workbuddy.login_state', return_value=LoginState(True)):
                with mock.patch('signin.platforms.doubao.login_state', return_value=LoginState(True)):
                    self.assertEqual(settings.problems(form), [])

    def test_nothing_enabled_is_reported(self):
        form = _form()
        form['enabled'] = {k: False for k in platforms.keys()}
        problems = settings.problems(form)
        self.assertEqual(len(problems), 1)

    def test_qoder_requires_client_login(self):
        form = _form()
        form['enabled']['qoder'] = True
        problems = settings.problems(form)
        self.assertTrue(any('登录' in text for _, text in problems))

    def test_ready_helper(self):
        form = _form()
        form['enabled']['qoder'] = True
        mock.patch.stopall()
        with mock.patch('signin.platforms.qoder.login_state', return_value=LoginState(True)):
            self.assertTrue(settings.ready(form, 'qoder'))
        self.assertFalse(settings.ready(form, 'trae'))


class CredentialTest(unittest.TestCase):
    def test_masked(self):
        self.assertIn('***', settings.credential_text('pt-abcdefgh'))
        self.assertEqual(settings.credential_text(''), '未填写')


class SaveTest(unittest.TestCase):
    def test_save_drops_internal_key(self):
        cfg = config.load(None)
        cfg['_path'] = 'C:/tmp/config.json'
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_tmp_cfg.json')
        try:
            settings.save_config(path, cfg)
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            self.assertNotIn('_path', data)
            self.assertIn('trae', data)
        finally:
            if os.path.exists(path):
                os.remove(path)


class TaskCommandTest(unittest.TestCase):
    def test_task_name_is_per_platform(self):
        self.assertEqual(settings.task_name('qoder'), 'SignInDailyCheckin_qoder')
        self.assertEqual(settings.task_name('trae'), 'SignInDailyCheckin_trae')
        self.assertNotEqual(settings.task_name('qoder'), settings.task_name('trae'))

    def test_install_command_has_platform(self):
        cmd = settings.task_command(r'C:\repo', '10:10', 'qoder')
        self.assertEqual(cmd[0], 'powershell.exe')
        self.assertTrue(any('install_task.ps1' in part for part in cmd))
        self.assertIn('-Time', cmd)
        self.assertIn('10:10', cmd)
        self.assertIn('-Platform', cmd)
        self.assertEqual(cmd[cmd.index('-Platform') + 1], 'qoder')

    def test_remove_command_has_platform(self):
        cmd = settings.remove_task_command(r'C:\repo', 'qoder')
        self.assertIn('-Remove', cmd)
        self.assertEqual(cmd[cmd.index('-Platform') + 1], 'qoder')

    def test_empty_platform_is_rejected(self):
        with self.assertRaises(ValueError):
            settings.task_command(r'C:\repo', '10:10', '')
        with self.assertRaises(ValueError):
            settings.remove_task_command(r'C:\repo', '')
        self.assertIn('未指定平台', settings.task_info('').error)

    def test_frozen_uses_schtasks_directly(self):
        """打包成 exe 后没有 scripts/ 目录，必须用 schtasks 登记 exe 自己，且只跑指定平台。"""
        with mock.patch.object(settings, "_frozen_exe", return_value=r"C:\dist\签到助手.exe"):
            cmd = settings.task_command(r'C:\repo', '09:05', 'workbuddy')
        self.assertEqual(cmd[0], 'schtasks')
        self.assertIn('/Create', cmd)
        self.assertEqual(cmd[cmd.index('/TN') + 1], settings.task_name('workbuddy'))
        self.assertIn('09:05', cmd)
        action = cmd[cmd.index('/TR') + 1]
        self.assertIn('签到助手.exe', action)
        self.assertIn('--only workbuddy', action)
        self.assertIn('--source scheduled', action)
        self.assertFalse(any('install_task.ps1' in part for part in cmd))

    def test_frozen_remove_uses_schtasks(self):
        with mock.patch.object(settings, "_frozen_exe", return_value=r"C:\dist\签到助手.exe"):
            cmd = settings.remove_task_command(r'C:\repo', 'doubao')
        self.assertEqual(cmd[0], 'schtasks')
        self.assertIn('/Delete', cmd)
        self.assertEqual(cmd[cmd.index('/TN') + 1], settings.task_name('doubao'))

    def test_task_state_tolerates_missing_stdout(self):
        class _Out:
            returncode = 0
            stdout = None
            stderr = None

        with mock.patch('subprocess.run', return_value=_Out()):
            self.assertEqual(settings.task_state('trae'), '已挂载')

    def test_task_state_not_registered(self):
        class _Out:
            returncode = 1
            stdout = ''
            stderr = 'ERROR: The system cannot find the file.'

        with mock.patch('subprocess.run', return_value=_Out()):
            self.assertEqual(settings.task_state('qoder'), '未挂载')

    def test_task_state_query_failure_is_reported(self):
        with mock.patch('subprocess.run', side_effect=PermissionError('denied')):
            info = settings.task_info('trae')
            state = settings.task_state('trae')
        self.assertFalse(info.registered)
        self.assertTrue(info.error)
        self.assertIn('查询失败', state)

    def test_query_uses_per_platform_name(self):
        with mock.patch('subprocess.run', return_value=mock.Mock(returncode=1, stdout='', stderr='')) as run:
            settings.task_info('qoder')
        query_cmd = run.call_args[0][0]
        self.assertIn(settings.task_name('qoder'), query_cmd)

    def test_parse_english_output(self):
        text = ("TaskName:      \\SignInDailyCheckin_trae\n"
                "Next Run Time: 2026/11/18 10:10:00\n"
                "Status:        Ready\n"
                "Last Run Time: 2026/11/17 10:10:00\n"
                "Last Result:   0\n")
        info = settings._parse_schtasks(text)
        self.assertTrue(info.registered)
        self.assertEqual(info.next_run, '2026/11/18 10:10:00')
        self.assertEqual(info.last_run, '2026/11/17 10:10:00')
        self.assertEqual(info.last_result, '0')
        self.assertEqual(info.time_text, '10:10')
        self.assertTrue(info.last_succeeded)

    def test_parse_chinese_output(self):
        text = ("任务名:         \\SignInDailyCheckin_qoder\n"
                "下次运行时间:   2026/11/18 09:05:00\n"
                "状态:           准备就绪\n"
                "上次运行时间:   2026/11/17 09:05:00\n"
                "上次结果:       0\n")
        info = settings._parse_schtasks(text)
        self.assertTrue(info.registered)
        self.assertEqual(info.next_run, '2026/11/18 09:05:00')
        self.assertEqual(info.time_text, '09:05')
        self.assertTrue(info.last_succeeded)

    def test_last_result_nonzero_is_not_success(self):
        info = settings._parse_schtasks("Last Result:   1\n")
        self.assertFalse(info.last_succeeded)

    def test_schedule_roundtrip(self):
        cfg = {'trae': {'enabled': True, 'schedule': {'enabled': False, 'time': '10:10'}}}
        self.assertEqual(settings.schedule_of(cfg, 'trae')['time'], '10:10')
        out = settings.set_schedule(cfg, 'trae', True, '09:05')
        self.assertEqual(out['trae']['schedule'], {'enabled': True, 'time': '09:05'})
        # 原对象不被改动
        self.assertFalse(cfg['trae']['schedule']['enabled'])
        self.assertEqual(settings.schedule_of(out, 'qoder')['enabled'], False)


class TaskPathTest(unittest.TestCase):
    """项目文件夹搬家后，计划任务仍指向旧路径：要能识别出来并提示重建。"""

    def test_extracts_exe_path(self):
        action = '"C:\\Old\\dist\\签到助手.exe" run --only trae --source scheduled'
        self.assertEqual(settings.action_program(action), 'C:\\Old\\dist\\签到助手.exe')

    def test_extracts_vbs_path(self):
        action = 'wscript.exe C:\\Old\\scripts\\run_hidden.vbs trae'
        self.assertEqual(settings.action_program(action), 'C:\\Old\\scripts\\run_hidden.vbs')

    def test_missing_program_is_stale(self):
        self.assertTrue(settings.action_is_stale('C:\\no-such-dir-xyz\\a.exe run --only trae'))
        self.assertFalse(settings.action_is_stale(f'"{os.sys.executable}" run'))

    def test_stale_status_text_asks_to_rebuild(self):
        info = settings.TaskInfo(registered=True, next_run='2026/12/8 9:40:00')
        info.stale = True
        self.assertIn('重建', info.status_text())
        self.assertFalse(settings.TaskInfo(registered=True).stale)


if __name__ == '__main__':
    unittest.main()
