import json
import os
import stat
import threading
import time
import uuid

import pytest

from tg_inbox.voice_node import VoiceNode


def wait(node, request_id):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        result = node.get_request(request_id)
        if result['status'] not in ('accepted', 'running'):
            return result
        time.sleep(.01)
    raise AssertionError('request did not finish')


def output(thread_id, message='answer'):
    events = [
        {'type': 'thread.started', 'thread_id': thread_id},
        {'type': 'item.completed', 'item': {'type': 'command_execution', 'text': 'secret'}},
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': message}},
        {'type': 'turn.completed'},
    ]
    return '\n'.join(map(json.dumps, events))


def test_enable_oneshot_persistent_and_restart(tmp_path):
    session = str(uuid.uuid4())
    calls = []
    def runner(argv, text, timeout, cancel, cwd):
        calls.append((argv, text, cwd))
        return 0, output(session), ''
    path = tmp_path / 'voice.db'
    node = VoiceNode(path, tmp_path, runner)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    with pytest.raises(RuntimeError):
        node.submit('hello')
    node.set_enabled(True)
    once = wait(node, node.submit('hello'))
    assert once['status'] == 'completed' and once['response'] == 'answer'
    assert not node.get_status()['has_session']
    assert wait(node, node.submit('first', persistent=True))['status'] == 'completed'
    node = VoiceNode(path, tmp_path, runner)
    assert node.get_status() == {'enabled': True, 'has_session': True}
    assert wait(node, node.submit('next', persistent=True))['status'] == 'completed'
    assert calls[0][0][:3] == ['codex', 'exec', '--json']
    assert calls[2][0][2] == 'resume' and session in calls[2][0]
    assert '--ephemeral' in calls[0][0]
    assert 'только по конкретному поручению пользователя' in calls[0][1]
    assert len(node.history()) == 3
    node.set_enabled(False)
    with pytest.raises(RuntimeError):
        node.submit('disabled')


def test_queue_serialization_cancel_and_failure(tmp_path):
    started = threading.Event()
    release = threading.Event()
    calls = []
    def runner(argv, text, timeout, cancel, cwd):
        calls.append(text)
        started.set()
        release.wait(2)
        return 0, output(str(uuid.uuid4())), ''
    node = VoiceNode(tmp_path / 'voice.db', tmp_path, runner)
    node.set_enabled(True)
    first = node.submit('first')
    assert started.wait(1)
    second = node.submit('second')
    assert node.get_request(first)['status'] == 'running'
    assert node.get_request(second)['status'] == 'accepted'
    node.set_enabled(False)
    release.set()
    assert wait(node, first)['status'] == 'cancelled'
    assert wait(node, second)['status'] == 'cancelled'
    assert len(calls) == 1
    node.set_enabled(True)
    node.runner = lambda *args: (0, '{"type":"turn.completed"}', '')
    assert wait(node, node.submit('bad'))['status'] == 'failed'
    def timeout(*args):
        raise TimeoutError()
    node.runner = timeout
    assert wait(node, node.submit('slow'))['status'] == 'timeout'
    with pytest.raises(ValueError):
        node.submit(' ')
    with pytest.raises(ValueError):
        node.submit('x' * 8001)
