"""剪辑参数校验与任务提交编排（Web / 桌面共用）。"""
import os

from xlvideo.clip import ClipMode, ClipTask

from . import ServiceError
from .file_manager import validate_path

MAX_CLIP_ITEMS = 200


def parse_clip_number(value, field_name, allow_zero=True):
    """解析剪辑秒数，返回 (数值, 错误信息)。"""
    if value is None or str(value).strip() == '':
        return 0.0, None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None, '%s必须是数字' % field_name
    if number < 0 or (number == 0 and not allow_zero):
        return None, '%s必须大于0' % field_name
    return number, None


def parse_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def validate_clip_items(items, max_items=MAX_CLIP_ITEMS):
    if not isinstance(items, list) or not items:
        raise ServiceError('文件列表不能为空')
    if len(items) > max_items:
        raise ServiceError('单次最多处理 %d 个文件' % max_items)
    return items


def _resolve_file(path, roots):
    path = (path or '').strip()
    real_path, err = validate_path(path, roots)
    if err:
        return None, path, err
    if not os.path.isfile(real_path):
        return None, real_path, '文件不存在'
    return real_path, real_path, None


def preview_clip_tasks(items, data, processor, roots, max_items=MAX_CLIP_ITEMS) -> dict:
    """预检剪辑参数：时长、裁剪秒数、字幕文件。"""
    validate_clip_items(items, max_items)
    results = []

    for item in items:
        if not isinstance(item, dict):
            results.append({'error': '无效的文件项'})
            continue

        real_path, display_path, err = _resolve_file(item.get('path'), roots)
        if err:
            results.append({'path': display_path, 'error': err})
            continue

        entry = {'path': real_path, 'name': os.path.basename(real_path)}

        start, start_err = parse_clip_number(item.get('trim_start'), '开头裁剪秒数')
        end, end_err = parse_clip_number(item.get('trim_end'), '结尾裁剪秒数')
        if start_err or end_err:
            entry['error'] = start_err or end_err
            results.append(entry)
            continue
        entry['trim_start'] = start
        entry['trim_end'] = end

        enable_sub = parse_bool(item.get('enable_subtitle', data.get('enable_subtitle', False)))
        entry['enable_subtitle'] = enable_sub

        if start == 0 and end == 0 and not enable_sub:
            entry['error'] = '请至少启用字幕或设置裁剪秒数'
            results.append(entry)
            continue

        try:
            duration = processor.get_duration(real_path)
            entry['duration'] = round(duration, 2)
            if start + end >= duration:
                entry['error'] = (
                    '裁剪时间无效：开头 %s 秒 + 结尾 %s 秒 已超出视频时长 %.2f 秒'
                    % (start, end, duration)
                )
        except Exception as exc:
            entry['error'] = str(exc)
            results.append(entry)
            continue

        if enable_sub:
            all_subs = processor.find_all_subtitles(real_path)
            if all_subs:
                selected = all_subs[0]
                entry['subtitle_path'] = selected
                entry['subtitle_name'] = os.path.basename(selected)
                if len(all_subs) > 1:
                    entry['warning'] = '发现 %d 个同名字幕，已选用 %s' % (
                        len(all_subs), os.path.basename(selected)
                    )
            else:
                entry['subtitle_path'] = None
                entry['warning'] = '已启用字幕但未找到同名字幕文件，将仅执行裁剪'
        else:
            entry['subtitle_path'] = None

        results.append(entry)

    return {'success': True, 'results': results}


def add_clip_tasks(items, data, clip_manager, roots, processor, max_items=MAX_CLIP_ITEMS) -> dict:
    """批量提交剪辑任务，返回与网页端相同结构的响应。"""
    validate_clip_items(items, max_items)

    mode_value = (data.get('mode') or ClipMode.STREAM_COPY.value).strip()
    try:
        mode = ClipMode(mode_value)
    except ValueError:
        raise ServiceError('无效的处理模式')

    results = []
    valid_count = 0

    for item in items:
        if not isinstance(item, dict):
            results.append({'success': False, 'error': '无效的文件项'})
            continue

        real_path, display_path, err = _resolve_file(item.get('path'), roots)
        if err:
            results.append({'path': display_path, 'success': False, 'error': err})
            continue

        start, start_err = parse_clip_number(
            item.get('trim_start', data.get('trim_start', 0)), '开头裁剪秒数'
        )
        end, end_err = parse_clip_number(
            item.get('trim_end', data.get('trim_end', 0)), '结尾裁剪秒数'
        )
        if start_err or end_err:
            results.append({'path': real_path, 'success': False, 'error': start_err or end_err})
            continue

        enable_sub = parse_bool(item.get('enable_subtitle', data.get('enable_subtitle', False)))
        if start == 0 and end == 0 and not enable_sub:
            results.append({
                'path': real_path, 'success': False,
                'error': '请至少启用字幕或设置裁剪秒数',
            })
            continue

        item_mode_value = item.get('mode') or mode_value
        try:
            item_mode = ClipMode(item_mode_value)
        except ValueError:
            results.append({'path': real_path, 'success': False, 'error': '无效的处理模式'})
            continue

        try:
            duration = processor.get_duration(real_path)
            if start + end >= duration:
                results.append({
                    'path': real_path, 'success': False,
                    'error': '裁剪时间无效：开头 %s 秒 + 结尾 %s 秒已超出视频时长 %.2f 秒'
                             % (start, end, duration),
                })
                continue
        except Exception as exc:
            results.append({'path': real_path, 'success': False, 'error': str(exc)})
            continue

        subtitle_path = None
        warning = ''
        if enable_sub:
            subtitle_path = (item.get('subtitle_path') or '').strip() or processor.find_subtitle(real_path)
            if subtitle_path:
                sub_real, sub_err = validate_path(subtitle_path, roots)
                if sub_err or not os.path.isfile(sub_real or ''):
                    subtitle_path = None
                    warning = '指定的字幕文件不存在，将仅执行裁剪'
                else:
                    subtitle_path = sub_real
            else:
                warning = '已启用字幕但未找到同名字幕文件，将仅执行裁剪'

        output_path = processor.build_output_path(real_path, clip_manager.used_output_paths)
        task = ClipTask(
            task_id=clip_manager._get_next_task_id(),
            input_path=real_path,
            trim_start=start,
            trim_end=end,
            mode=item_mode,
            subtitle_path=subtitle_path,
            output_path=output_path,
            duration=duration,
            enable_subtitle=enable_sub,
        )
        task.warning_message = warning
        clip_manager.add_task(task)
        valid_count += 1
        results.append({
            'path': real_path, 'success': True,
            'task_id': task.task_id, 'output_path': output_path,
            'warning': warning,
        })

    return {
        'success': valid_count > 0,
        'submitted': valid_count,
        'results': results,
        'message': '已提交 %d 个剪辑任务' % valid_count if valid_count else '没有可提交的任务',
    }
