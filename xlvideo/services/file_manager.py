"""目录浏览、文件名计算与批量重命名规则（Web / 桌面共用）。"""
import os
import re
from datetime import datetime

from . import ServiceError

VALID_RENAME_MODES = (
    'find_replace', 'add_prefix', 'add_suffix', 'sequential',
    'delete_chars', 'case_convert', 'regex_replace',
)

_ILLEGAL_CHARS_RE = re.compile(r'[\\/:*?"<>|]')


def validate_path(path, allowed_roots):
    """校验路径位于允许根目录内，返回 (real_path, error_message)。"""
    if not path:
        return None, '路径不能为空'
    try:
        real = os.path.realpath(path)
    except Exception:
        return None, '无效路径'
    for allowed in allowed_roots or ():
        try:
            allowed_real = os.path.realpath(allowed)
        except Exception:
            continue
        if real == allowed_real or real.startswith(allowed_real + os.sep):
            return real, None
    return None, '路径不在允许的目录范围内'


def require_path(path, allowed_roots) -> str:
    real, err = validate_path(path, allowed_roots)
    if err:
        raise ServiceError(err, 400)
    return real


def split_filename(filename: str):
    base, ext = os.path.splitext(filename)
    return base, ext[1:] if ext else ''


def sanitize_filename(name: str) -> str:
    return _ILLEGAL_CHARS_RE.sub('_', name).strip()


def compute_new_name(mode, filename, params, index):
    """计算新文件名，返回 (new_base, new_ext)，规则与网页端一致。"""
    base, ext = split_filename(filename)

    if mode == 'find_replace':
        find = params.get('find', '')
        replace = params.get('replace', '')
        new_base = base.replace(find, replace) if find else base
        return new_base, ext

    if mode == 'add_prefix':
        return params.get('prefix', '') + base, ext

    if mode == 'add_suffix':
        return base + params.get('suffix', ''), ext

    if mode == 'sequential':
        fmt = params.get('format', '文件_{seq}')
        try:
            start = int(params.get('start', 1))
            step = int(params.get('step', 1))
            pad = int(params.get('pad', 2))
        except (TypeError, ValueError):
            start, step, pad = 1, 1, 2
        seq = start + index * step
        if '{seq' in fmt:
            try:
                new_base = fmt.format(seq=seq)
            except Exception:
                new_base = fmt.replace('{seq}', str(seq).zfill(pad))
        else:
            new_base = fmt + str(seq).zfill(pad)
        return new_base, ext

    if mode == 'delete_chars':
        # 首尾替换：把标题开头/结尾 x 个字符替换为指定文本；替换文本留空即删除。
        # 仅处理标题（不含扩展名），扩展名原样保留。
        direction = params.get('direction', 'start')
        replacement = params.get('replacement', '') or ''
        try:
            count = int(params.get('count', 0))
        except (TypeError, ValueError):
            count = 0
        if count <= 0 or not base:
            return base, ext
        count = min(count, len(base))
        if direction == 'end':
            new_base = base[:-count] + replacement
        else:
            new_base = replacement + base[count:]
        # 整个标题被替换且替换文本为空会产生空名，此时保持原名不变
        if not new_base:
            return base, ext
        return new_base, ext

    if mode == 'case_convert':
        case = params.get('case', 'lower')
        if case == 'lower':
            new_base = base.lower()
        elif case == 'upper':
            new_base = base.upper()
        elif case == 'capitalize':
            new_base = base[:1].upper() + base[1:].lower() if base else base
        elif case == 'title':
            new_base = base.title()
        else:
            new_base = base
        return new_base, ext

    if mode == 'regex_replace':
        pattern = params.get('pattern', '')
        replacement = params.get('replacement', '')
        if pattern:
            try:
                new_base = re.sub(pattern, replacement, base)
            except re.error:
                new_base = base
        else:
            new_base = base
        return new_base, ext

    return base, ext


def list_root_directories(allowed_roots) -> dict:
    dirs = []
    for directory in allowed_roots or ():
        if os.path.isdir(directory):
            dirs.append({
                'name': os.path.basename(directory) or directory,
                'path': directory,
                'type': 'directory',
            })
    return {'success': True, 'directories': dirs, 'files': [], 'current': ''}


def list_directory(path, allowed_roots) -> dict:
    real_path = require_path(path, allowed_roots)
    if not os.path.isdir(real_path):
        raise ServiceError('不是有效目录', 400)
    try:
        entries = sorted(os.listdir(real_path))
    except PermissionError:
        raise ServiceError('无权限访问该目录', 403)

    directories = []
    files = []
    for name in entries:
        full = os.path.join(real_path, name)
        if os.path.isdir(full):
            directories.append({'name': name, 'path': full, 'type': 'directory'})
        elif os.path.isfile(full):
            stat = os.stat(full)
            base, ext = split_filename(name)
            files.append({
                'name': name,
                'path': full,
                'base': base,
                'ext': ext,
                'size': stat.st_size,
                'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M'),
                'type': 'file',
            })

    return {'success': True, 'directories': directories, 'files': files, 'current': real_path}


def rename_single_file(path, new_base, new_ext, allowed_roots) -> dict:
    if not path or not new_base:
        raise ServiceError('文件路径和新文件名不能为空', 400)
    real_old = require_path(path, allowed_roots)
    if not os.path.exists(real_old):
        raise ServiceError('文件不存在', 404)

    new_ext = (new_ext or '').strip().lstrip('.')
    new_name = new_base if not new_ext else '%s.%s' % (new_base, new_ext)
    new_name = sanitize_filename(new_name)
    if not new_name:
        raise ServiceError('新文件名无效', 400)

    new_path = os.path.join(os.path.dirname(real_old), new_name)
    if os.path.exists(new_path) and os.path.realpath(new_path) != real_old:
        raise ServiceError('目标文件已存在: %s' % new_name, 409)

    try:
        os.rename(real_old, new_path)
    except OSError as exc:
        raise ServiceError(str(exc), 500)
    return {'success': True, 'old_path': real_old, 'new_path': new_path, 'new_name': new_name}


def _validate_rename_request(files, mode):
    if mode not in VALID_RENAME_MODES:
        raise ServiceError('不支持的模式: %s' % mode, 400)
    if not files or not isinstance(files, list):
        raise ServiceError('请选择至少一个文件', 400)


def _build_previews(files, mode, params, allowed_roots):
    validated = []
    for file_path in files:
        real, err = validate_path(file_path, allowed_roots)
        if err:
            raise ServiceError('路径校验失败: %s - %s' % (file_path, err), 400)
        if not os.path.isfile(real):
            raise ServiceError('文件不存在: %s' % file_path, 404)
        validated.append(real)

    previews = []
    for index, real_path in enumerate(validated):
        old_name = os.path.basename(real_path)
        new_base, new_ext = compute_new_name(mode, old_name, params or {}, index)
        new_name = new_base if not new_ext else '%s.%s' % (new_base, new_ext)
        new_name = sanitize_filename(new_name) or old_name
        parent = os.path.dirname(real_path)
        new_path = os.path.join(parent, new_name)
        previews.append({
            'old_name': old_name,
            'new_name': new_name,
            'old_path': real_path,
            'new_path': new_path,
            'changed': os.path.basename(new_path) != old_name,
        })
    return previews


def check_conflicts(previews) -> str:
    """返回冲突说明；无冲突返回空字符串。预览与执行共用同一套判定。"""
    for item in previews:
        if item['new_path'] != item['old_path'] and os.path.exists(item['new_path']):
            return '目标文件已存在: %s（来源: %s）' % (item['new_name'], item['old_name'])

    seen_targets = {}
    for item in previews:
        if not item['changed']:
            continue
        key = item['new_path']
        if key in seen_targets:
            return '批量内名称冲突: %s 和 %s 的新名称都是 %s' % (
                item['old_name'], seen_targets[key], item['new_name']
            )
        seen_targets[key] = item['old_name']
    return ''


def _check_conflicts(previews) -> None:
    conflict = check_conflicts(previews)
    if conflict:
        raise ServiceError(conflict, 409)


def batch_rename(files, mode, params, allowed_roots, preview_only=False) -> dict:
    """预览或执行批量重命名，返回与网页端相同结构的响应。"""
    _validate_rename_request(files, mode)
    previews = _build_previews(files, mode, params, allowed_roots)

    if preview_only:
        return {'success': True, 'previews': previews}

    _check_conflicts(previews)

    renamed = []
    errors = []
    for item in previews:
        if not item['changed']:
            continue
        try:
            os.rename(item['old_path'], item['new_path'])
            renamed.append({'old': item['old_name'], 'new': item['new_name']})
        except OSError as exc:
            errors.append({'old': item['old_name'], 'error': str(exc)})

    return {
        'success': len(errors) == 0,
        'renamed': renamed,
        'errors': errors,
        'total': len(renamed) + len(errors),
    }
