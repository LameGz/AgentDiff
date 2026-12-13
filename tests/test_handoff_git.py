"""Offline tests for comparisons between two committed Git snapshots."""
import subprocess

import pytest

from app import handoff_git as compare


def git(root, *args):
    return subprocess.check_output(
        ['git', '-C', str(root), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
         '-c', 'commit.gpgSign=false', *args], text=True, encoding='utf-8').strip()


def commit(root):
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'local test', '--allow-empty')
    return git(root, 'rev-parse', 'HEAD')


def test_changed_paths_include_both_ends_of_rename_and_ignore_local_changes(tmp_path, monkeypatch):
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'config', 'diff.renames', 'true')
    for name in ['old.txt', 'removed.txt', 'edited.txt']:
        (tmp_path / name).write_text(name, encoding='utf-8')
    before = commit(tmp_path)
    dest = tmp_path / 'nested'
    dest.mkdir()
    (tmp_path / 'old.txt').rename(dest / '新名字 [1].txt')
    (tmp_path / 'removed.txt').unlink()
    (tmp_path / 'edited.txt').write_text('changed', encoding='utf-8')
    (tmp_path / '-new.txt').write_text('new', encoding='utf-8')
    after = commit(tmp_path)
    (tmp_path / 'untracked.txt').write_text('ignore', encoding='utf-8')
    # Verify the process boundary while still exercising real Git.
    run = subprocess.run

    def offline_run(command, **options):
        assert options['env']['GIT_NO_LAZY_FETCH'] == '1'
        assert options['env']['GIT_ALLOW_PROTOCOL'] == ''
        if 'diff' in command:
            assert '--no-ext-diff' in command and '--no-textconv' in command
        return run(command, **options)

    monkeypatch.setattr(subprocess, 'run', offline_run)
    monkeypatch.setenv('GIT_EXTERNAL_DIFF', 'does-not-exist')
    monkeypatch.setenv('GIT_DIR', str(dest))
    assert compare.changed_paths(tmp_path, before, after) == [
        '-new.txt', 'edited.txt', 'nested/新名字 [1].txt', 'old.txt', 'removed.txt']


@pytest.mark.parametrize('algorithm', ['sha1', 'sha256'])
def test_equal_and_empty_commits_require_real_commit_objects(tmp_path, algorithm):
    git(tmp_path, 'init', '-q', '-b', 'main', '--object-format=' + algorithm)
    before = commit(tmp_path)
    assert compare.changed_paths(tmp_path, before, before) == []
    assert compare.changed_paths(tmp_path, before, commit(tmp_path)) == []
    tree = git(tmp_path, 'rev-parse', 'HEAD^{tree}')
    for bad in ['HEAD', '0' * len(before), before[:-1], tree, None]:
        with pytest.raises(ValueError, match='^history_unavailable$'):
            compare.changed_paths(tmp_path, bad, bad)


def test_a_sibling_or_older_commit_cannot_resume_even_with_identical_files(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main')
    root = commit(tmp_path)
    left = commit(tmp_path)
    git(tmp_path, 'switch', '-qc', 'other', root)
    git(tmp_path, 'commit', '-qm', 'different message', '--allow-empty')
    right = git(tmp_path, 'rev-parse', 'HEAD')
    for target in (root, right):
        with pytest.raises(ValueError, match='^history_diverged$'):
            compare.changed_paths(tmp_path, left, target)


def test_invalid_or_excessive_diff_is_not_partially_accepted():
    header = b':100644 100644 abc123 def456 M\0'
    for raw in (header + b'../out\0', header + b'\xff\0', b'partial', header + b'absolute\\file\0',
                header + b'/absolute\0', header + b'\0', (header + b'f\0') * 4097):
        with pytest.raises(ValueError, match='^diff_unavailable$'):
            compare._paths(raw)


def test_changed_submodule_is_not_a_regular_file(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main')
    before = commit(tmp_path)
    git(tmp_path, 'update-index', '--add', '--cacheinfo', f'160000,{before},vendor/module')
    git(tmp_path, 'commit', '-qm', 'gitlink')
    after = git(tmp_path, 'rev-parse', 'HEAD')
    with pytest.raises(ValueError, match='^diff_unavailable$'):
        compare.changed_paths(tmp_path, before, after)


@pytest.mark.parametrize('algorithm', ['sha1', 'sha256'])
def test_snapshot_selects_committed_bytes_offline_in_one_batch(tmp_path, monkeypatch, algorithm):
    git(tmp_path, 'init', '-q', '-b', 'main', '--object-format=' + algorithm)
    git(tmp_path, 'config', 'core.autocrlf', 'false')
    folder = tmp_path / 'src'
    folder.mkdir()
    files = {'src/中文 名.py': b'a\nb\n', 'binary': b'\x00\xff\n', 'empty': b'', 'dup': b'a\nb\n'}
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    head = commit(tmp_path)
    expected = {name: (git(tmp_path, 'rev-parse', f'{head}:{name}'), len(data))
                for name, data in files.items()}
    (folder / '中文 名.py').write_bytes(b'not part of that commit')
    (tmp_path / 'new').write_bytes(b'local only')
    commit(tmp_path)
    (tmp_path / 'empty').write_bytes(b'uncommitted')
    popen = subprocess.Popen
    commands = []

    def offline(command, **options):
        assert options['env']['GIT_NO_LAZY_FETCH'] == '1'
        assert options['env']['GIT_ALLOW_PROTOCOL'] == ''
        assert options['env']['GIT_NO_REPLACE_OBJECTS'] == '1'
        assert not any(arg in files for arg in command)
        commands.append(command)
        return popen(command, **options)

    monkeypatch.setattr(subprocess, 'Popen', offline)
    monkeypatch.setenv('GIT_DIR', str(folder))
    assert compare.tree_blobs(folder, head) == expected
    assert compare.read_blobs(tmp_path, expected) == files
    assert compare.read_blobs(tmp_path, {}) == {}
    assert len([cmd for cmd in commands if 'cat-file' in cmd and '--batch' in cmd]) == 1


def test_snapshot_ignores_symlink_gitlink_invalid_bytes_and_newline_paths(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main')
    (tmp_path / 'ok').write_bytes(b'ok')
    head = commit(tmp_path)
    oid = git(tmp_path, 'rev-parse', 'HEAD:ok')
    # Build a tree without checking out names that some OSes cannot represent.
    data = b''.join(b'100755 blob ' + oid.encode() + b'\t' + name + b'\0'
                    for name in [b'valid', b'x\nfoo', b'\xff', b'\tx', b'x' * 257])
    data += f'120000 blob {oid}\talias\000160000 commit {head}\tmodule\000'.encode()
    tree = subprocess.check_output(['git', '-C', str(tmp_path), 'mktree', '-z'], input=data).strip()
    snapshot = git(tmp_path, 'commit-tree', tree.decode(), '-m', 'special paths')
    assert compare.tree_blobs(tmp_path, snapshot) == {'valid': (oid, 2)}


def test_snapshot_requires_full_commit_and_verified_blob_sizes(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main')
    head = commit(tmp_path)
    assert compare.tree_blobs(tmp_path, head) == {}
    (tmp_path / 'secret-name').write_bytes(b'abc')
    head = commit(tmp_path)
    blob = git(tmp_path, 'rev-parse', 'HEAD:secret-name')
    tree = git(tmp_path, 'rev-parse', 'HEAD^{tree}')
    git(tmp_path, 'tag', '-a', 'annotated', '-m', 'tag')
    for bad in [git(tmp_path, 'rev-parse', 'annotated'), blob, tree, head[:9], 'HEAD', '0' * 40]:
        with pytest.raises(ValueError, match='^history_unavailable$'):
            compare.tree_blobs(tmp_path, bad)
    for oid, size in [(head, 3), (blob, 2), (blob, 4), (blob, -1), ('HEAD', 3), ('0' * 40, 3)]:
        with pytest.raises(ValueError, match='^snapshot_unavailable$'):
            compare.read_blobs(tmp_path, {'secret-name': (oid, size)})
    for invalid in [{'x': (blob,)}, {'x': None}, {'../outside': (blob, 3)}]:
        with pytest.raises(ValueError, match='^snapshot_unavailable$'):
            compare.read_blobs(tmp_path, invalid)


def test_snapshot_exact_batch_budget_with_long_object_ids(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main', '--object-format=sha256')
    data = b'\0' * 16384
    (tmp_path / 'same').write_bytes(data)
    head = commit(tmp_path)
    info = compare.tree_blobs(tmp_path, head)['same']
    # 256 distinct files can share the same blob. Requests exceed a 16 KiB pipe.
    files = {f'file-{i}': info for i in range(256)}
    assert compare.read_blobs(tmp_path, files) == dict.fromkeys(files, data)


def test_snapshot_limits_are_enforced_before_returning_partial_data(tmp_path, monkeypatch):
    git(tmp_path, 'init', '-q', '-b', 'main')
    for name in ['a', 'b']:
        (tmp_path / name).write_bytes(b'content')
    head = commit(tmp_path)
    blobs = compare.tree_blobs(tmp_path, head)
    monkeypatch.setattr(compare, '_MAX_TREE_ENTRIES', 1)
    with pytest.raises(ValueError, match='^snapshot_limit$'):
        compare.tree_blobs(tmp_path, head)
    monkeypatch.setattr(compare, '_MAX_TREE_BYTES', 8)
    with pytest.raises(ValueError, match='^snapshot_limit$'):
        compare.tree_blobs(tmp_path, head)
    oid = blobs['a'][0]
    for selection in [{'x': (oid, 262145)}, {str(i): (oid, 1) for i in range(257)},
                      {str(i): (oid, 262144) for i in range(17)}]:
        with pytest.raises(ValueError, match='^snapshot_limit$'):
            compare.read_blobs(tmp_path, selection)
