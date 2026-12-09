"""批量下载解析与提交编排（Web / 桌面共用）。"""
import math
import re

from . import ServiceError

MAX_BATCH_ITEMS = 200

_LINE_RE = re.compile(r'^(.*\S)\s+(\S+)$')
_URL_RE = re.compile(r'^https?://', re.I)
_ZERO_WIDTH_RE = re.compile(r'[\u200B-\u200D\uFEFF]')


def normalize_batch_text(raw) -> str:
    """与网页端一致：去 BOM/零宽字符，统一换行，U+2028/2029 当空白。"""
    text = raw or ''
    if text.startswith('\ufeff'):
        text = text[1:]
    text = _ZERO_WIDTH_RE.sub('', text)
    text = text.replace('\u2028', ' ').replace('\u2029', ' ')
    text = re.sub(r'\r\n?', '\n', text)
    return text


def parse_batch_text(raw) -> dict:
    """解析「名称 链接」文本。

    返回 ``{"rows": [...], "submit_items": [...]}``。
    rows 保留无效/重复原因用于预览；submit_items 只含可提交项。
    """
    rows = []
    submit_items = []
    seen = {}

    for line_no, raw_line in enumerate(normalize_batch_text(raw).split('\n'), 1):
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue

        row = {'line': line_no, 'name': '', 'url': '', 'status': 'ok', 'reason': ''}
        match = _LINE_RE.match(line)
        if not match:
            row['status'] = 'invalid'
            row['reason'] = '缺少名称（格式：名称 链接）'
            rows.append(row)
            continue

        row['name'] = match.group(1).strip()
        row['url'] = match.group(2)

        if not row['name']:
            row['status'] = 'invalid'
            row['reason'] = '名称为空'
        elif not _URL_RE.match(row['url']):
            row['status'] = 'invalid'
            row['reason'] = '链接必须以 http:// 或 https:// 开头'
        elif row['url'] in seen:
            row['status'] = 'duplicate'
            row['reason'] = '与第 %s 行链接重复，已跳过' % seen[row['url']]
        else:
            seen[row['url']] = line_no
            submit_items.append({'line': line_no, 'name': row['name'], 'url': row['url']})
        rows.append(row)

    return {'rows': rows, 'submit_items': submit_items}


def build_task_headers(data: dict, config) -> dict:
    """任务级 UA/Referer 覆盖全局配置。"""
    headers = {}
    task_ua = (data.get('user_agent') or '').strip()
    task_ref = (data.get('referer') or '').strip()
    global_ua = config.get_user_agent()
    global_ref = config.get_referer()
    if task_ua:
        headers['User-Agent'] = task_ua
    elif global_ua:
        headers['User-Agent'] = global_ua
    if task_ref:
        headers['Referer'] = task_ref
    elif global_ref:
        headers['Referer'] = global_ref
    return headers


def parse_skip_params(data: dict):
    """解析分段下载参数，返回 (start, end, exact_cut, error)。非法值不静默置零。"""
    def read(name):
        raw = data.get(name, 0)
        if raw is None or raw == '':
            return 0.0, ''
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return 0.0, '%s 必须是非负数字（秒）' % name
        if not math.isfinite(value) or value < 0:
            return 0.0, '%s 必须是非负数字（秒）' % name
        return value, ''

    start, start_error = read('skip_start')
    end, end_error = read('skip_end')
    return start, end, bool(data.get('exact_cut')), start_error or end_error


def validate_batch_items(items, max_items: int = MAX_BATCH_ITEMS):
    """校验提交列表，返回 items；失败抛 ServiceError。"""
    if not isinstance(items, list) or not items:
        raise ServiceError('请提供至少一条任务（每行格式：名称 链接）')
    if len(items) > max_items:
        raise ServiceError('单次最多提交 %d 条任务，当前 %d 条' % (max_items, len(items)))
    return items


def add_batch_tasks(task_manager, items, *, headers, skip_start, skip_end, exact_cut,
                    max_items: int = MAX_BATCH_ITEMS) -> dict:
    """逐条提交批次任务，返回与网页端相同结构的统计与明细。"""
    validate_batch_items(items, max_items)

    results = []
    seen_urls = {}
    added = skipped = failed = 0

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            failed += 1
            results.append({
                'index': idx, 'line': None, 'name': '', 'url': '',
                'status': 'failed', 'task_id': None, 'task': None,
                'reason': '数据格式错误（每一项应为对象）'
            })
            continue

        line_no = item.get('line')
        line_no = line_no if isinstance(line_no, int) else None
        name = (item.get('name') or '').strip()
        url = (item.get('url') or '').strip()
        base = {'index': idx, 'line': line_no, 'name': name, 'url': url}

        if not name:
            failed += 1
            results.append({**base, 'status': 'failed', 'task_id': None,
                            'task': None, 'reason': '缺少名称（每行格式：名称 链接）'})
            continue

        if not url or not _URL_RE.match(url):
            failed += 1
            results.append({**base, 'status': 'failed', 'task_id': None,
                            'task': None, 'reason': '链接必须以 http:// 或 https:// 开头'})
            continue

        if url in seen_urls:
            skipped += 1
            results.append({**base, 'status': 'skipped', 'task_id': None,
                            'task': None,
                            'reason': '与本批次第 %s 条链接重复，已自动跳过' % seen_urls[url]})
            continue

        seen_urls[url] = idx + 1
        try:
            task = task_manager.add_task(
                url, name, headers=headers,
                skip_start=skip_start, skip_end=skip_end, exact_cut=exact_cut,
            )
            added += 1
            results.append({**base, 'status': 'added', 'task_id': task.task_id,
                            'task': task.to_dict(), 'reason': ''})
        except Exception as exc:
            failed += 1
            results.append({**base, 'status': 'failed', 'task_id': None,
                            'task': None, 'reason': str(exc)})

    return {
        'success': True,
        'total': len(items),
        'added': added,
        'skipped': skipped,
        'failed': failed,
        'results': results,
    }
