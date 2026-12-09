import json
import os
from datetime import datetime

from flask import Flask, render_template, request, jsonify
from flask_cors import CORS

from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.task_manager import TaskManager
from xlvideo.clip import ClipTaskManager
from xlvideo.tools_manager import ToolsManager
from xlvideo.ytdlp_manager import YtDlpManager
from xlvideo.services import ServiceError
from xlvideo.services.batch_download import (
    add_batch_tasks, build_task_headers, parse_skip_params,
)
from xlvideo.services.file_manager import (
    batch_rename, list_directory, list_root_directories, rename_single_file,
)
from xlvideo.services.clip_service import add_clip_tasks, preview_clip_tasks


def create_app():
    """创建 Flask 应用"""
    app = Flask(__name__)
    CORS(app)  # 启用跨域支持
    
    # 初始化管理器
    config = ConfigManager()
    logger = LogManager()
    task_manager = TaskManager()
    clip_manager = ClipTaskManager()
    tools_manager = ToolsManager()
    ytdlp_manager = YtDlpManager()
    # 启动时静默检测一次外部工具，前端轮询只读缓存；不阻塞启动流程
    tools_manager.detect()
    # 每天最多检查一次 yt-dlp 新版本，只记录结果，不自动安装
    ytdlp_manager.maybe_check_async()
    
    logger.info("Web 端应用启动")

    # ==================== 配置常量 ====================

    # 统一使用配置中的保存目录，避免与 config.get_save_directory() 两套基准不一致
    DATA_DIR = config.get_save_directory()
    os.makedirs(DATA_DIR, exist_ok=True)

    # ==================== 辅助函数 ====================

    def save_to_txt(record: dict):
        """保存接收到的数据到 txt 文件"""
        filename = os.path.join(DATA_DIR, "received_data.txt")
        with open(filename, 'a', encoding='utf-8') as f:
            f.write("=" * 50 + "\n")
            f.write(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"Tab ID: {record.get('tabId', '未知')}\n")
            f.write(f"动作: {record.get('action', '未知')}\n")
            f.write("数据:\n")
            data_content = record.get('data')
            if isinstance(data_content, dict):
                f.write(json.dumps(data_content, ensure_ascii=False, indent=2))
            else:
                f.write(str(data_content))
            f.write("\n" + "=" * 50 + "\n\n")

    def process_webhook_data(data):
        """处理 webhook 接收到的数据"""
        action = data.get('action')
        payload = data.get('data')
        tab_id = data.get('tabId')

        if action not in ('catch', 'addKey'):
            return jsonify({"error": f"Unsupported action: {action}"}), 400

        logger.info(f"Received {action} from tab {tab_id}")

        save_to_txt(data)

        if action == 'catch':
            if not isinstance(payload, dict):
                return jsonify({"error": "Expected data to be an object for action 'catch'"}), 400

            title = payload.get('title', '')
            url = payload.get('url', '')
            name = payload.get('name')
            size = payload.get('size')
            headers = payload.get('requestHeaders', {})

            logger.info(f"Captured file: name={name}, url={url}, size={size}, referer={headers.get('referer')}")

            if url:
                try:
                    task = task_manager.add_task(url, title if title else '')
                    logger.info(f"✓ 下载任务已添加 - Task ID: {task.task_id}, Title: {title}")
                    return jsonify({
                        "status": "ok",
                        "message": "Catch data received and download task added",
                        "task_id": task.task_id
                    }), 200
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ 添加下载任务失败: {error_msg}")
                    return jsonify({
                        "status": "warning",
                        "message": "Catch data received but failed to add download task",
                        "error": error_msg
                    }), 200
            else:
                return jsonify({"status": "ok", "message": "Catch data received (no URL)"}), 200

        elif action == 'addKey':
            if not isinstance(payload, str):
                return jsonify({"error": "Expected data to be a base64 string for action 'addKey'"}), 400
            logger.info(f"Received key (base64 length {len(payload)})")
            return jsonify({"status": "ok", "message": "Key data received"}), 200

        return jsonify({"error": "Internal error"}), 500

    # ==================== 路由定义 ====================
    
    @app.route('/')
    def index():
        """主页 - 渲染 HTML 模板"""
        return render_template('index.html')

    @app.route('/', methods=['POST'])
    def webhook_root():
        """Webhook 根路径 - 接收浏览器插件数据"""
        if not request.is_json:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        data = request.get_json()
        if not data:
            return jsonify({"error": "Invalid JSON body"}), 400
        return process_webhook_data(data)

    @app.route('/webhook', methods=['POST'])
    def webhook():
        """Webhook 接口 - 接收浏览器插件数据"""
        if not request.is_json:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        data = request.get_json()
        if not data:
            return jsonify({"error": "Invalid JSON body"}), 400
        return process_webhook_data(data)

    @app.route('/health', methods=['GET'])
    def health_check():
        """健康检查接口"""
        return jsonify({"status": "healthy", "timestamp": datetime.now().isoformat()}), 200

    @app.route('/api/tasks', methods=['GET'])
    def get_tasks():
        """获取所有任务列表"""
        tasks = task_manager.get_all_tasks()
        tasks_data = [task.to_dict() for task in tasks]
        return jsonify({
            'success': True,
            'tasks': tasks_data
        })
    
    @app.route('/api/tasks', methods=['POST'])
    def add_task():
        """添加新任务"""
        data = request.get_json(silent=True) or {}

        url = (data.get('url') or '').strip()
        custom_name = (data.get('custom_name') or '').strip()

        if not url:
            return jsonify({
                'success': False,
                'error': '请输入视频链接'
            }), 400

        # 构造下载请求头（可选）：任务级覆盖 > 全局设置 > 不附加
        headers = build_task_headers(data, config)
        skip_start, skip_end, exact_cut, skip_error = parse_skip_params(data)
        if skip_error:
            return jsonify({'success': False, 'error': skip_error}), 400

        try:
            task = task_manager.add_task(
                url, custom_name, headers=headers,
                skip_start=skip_start, skip_end=skip_end, exact_cut=exact_cut,
            )
            logger.info(
                f"Web 端添加任务: {task.task_id}, headers={list(headers.keys())}, "
                f"skip={skip_start}/{skip_end}, exact_cut={exact_cut}"
            )

            return jsonify({
                'success': True,
                'task': task.to_dict()
            })
        except Exception as e:
            logger.error(f"添加任务失败: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    @app.route('/api/tasks/batch', methods=['POST'])
    def add_tasks_batch():
        """
        批量添加下载任务

        Body:
            items: [{name, url, line?}]   1 ~ MAX_BATCH_ITEMS 条
            user_agent?, referer?         批次级，留空回退全局设置
            skip_start?, skip_end?, exact_cut?   批次级分段下载参数，适用于全部条目

        说明：客户端应已过滤「缺少名称 / 非 http(s)」的行，服务端仍逐条复验，
              并对批次内重复链接自动跳过。部分条目失败时仍返回 200，明细见 results。
        """
        data = request.get_json(silent=True) or {}
        items = data.get('items')

        headers = build_task_headers(data, config)
        skip_start, skip_end, exact_cut, skip_error = parse_skip_params(data)
        if skip_error:
            return jsonify({'success': False, 'error': skip_error}), 400

        try:
            result = add_batch_tasks(
                task_manager, items, headers=headers,
                skip_start=skip_start, skip_end=skip_end, exact_cut=exact_cut,
            )
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status

        logger.info(
            f"Web 端批量添加任务: 提交 {result['total']}, 成功 {result['added']}, "
            f"跳过 {result['skipped']}, 失败 {result['failed']}, "
            f"headers={list(headers.keys())}, skip={skip_start}/{skip_end}, "
            f"exact_cut={exact_cut}"
        )
        return jsonify(result)

    @app.route('/api/tasks/<int:task_id>/pause', methods=['POST'])
    def pause_task(task_id):
        """暂停任务"""
        if task_manager.pause_task(task_id):
            return jsonify({
                'success': True,
                'message': f'任务 {task_id} 已暂停'
            })
        else:
            return jsonify({
                'success': False,
                'error': f'无法暂停任务 {task_id}'
            }), 400
    
    @app.route('/api/tasks/<int:task_id>/cancel', methods=['POST'])
    def cancel_task(task_id):
        """取消任务"""
        if task_manager.cancel_task(task_id):
            return jsonify({
                'success': True,
                'message': f'任务 {task_id} 已取消'
            })
        else:
            return jsonify({
                'success': False,
                'error': f'无法取消任务 {task_id}'
            }), 400

    @app.route('/api/tasks/clear-completed', methods=['POST'])
    def clear_completed_tasks():
        """清空所有已完成的任务记录"""
        try:
            from xlvideo.engine import DownloadStatus

            tasks = task_manager.get_all_tasks()
            # 修复：使用枚举值进行比较
            completed_tasks = [task for task in tasks if task.get_status() == DownloadStatus.COMPLETED]

            logger.info(f"找到 {len(completed_tasks)} 个已完成的任务，开始清理...")

            count = 0
            for task in completed_tasks:
                try:
                    if task_manager.remove_task(task.task_id):
                        count += 1
                        logger.debug(f"成功删除任务 {task.task_id}")
                    else:
                        logger.warning(f"删除任务 {task.task_id} 失败，可能状态不允许")
                except Exception as e:
                    logger.error(f"删除任务 {task.task_id} 时出错: {str(e)}")

            logger.info(f"Web 端清空了 {count} 个已完成的任务记录")
            return jsonify({
                'success': True,
                'count': count,
                'message': f'已清空 {count} 个已完成的任务'
            })
        except Exception as e:
            logger.error(f"清空已完成任务失败: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    @app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
    def delete_task(task_id):
        """删除任务记录"""
        if task_manager.remove_task(task_id):
            logger.info(f"Web 端删除任务记录: {task_id}")
            return jsonify({
                'success': True,
                'message': f'任务 {task_id} 已删除'
            })
        else:
            return jsonify({
                'success': False,
                'error': f'无法删除任务 {task_id}'
            }), 400
    
    @app.route('/api/settings', methods=['GET'])
    def get_settings():
        """获取设置"""
        settings = {
            'save_directory': config.get_save_directory(),
            'allowed_directories': config.get_allowed_directories(),
            'max_concurrent_tasks': config.get_max_concurrent_tasks(),
            'cookies_file': config.get_cookies_file(),
            'convert_to_mp4': config.get_convert_to_mp4(),
            'user_agent': config.get_user_agent(),
            'referer': config.get_referer(),
            'config_dir': config.get_config_dir(),
            'cookie_files': config.list_cookie_files(),
            'ytdlp_auto_check': config.get_ytdlp_auto_check()
        }
        return jsonify({
            'success': True,
            'settings': settings
        })

    @app.route('/api/config/files', methods=['GET'])
    def get_config_files():
        """列出配置目录下的 txt 文件（供 Cookies 选择器使用）"""
        return jsonify({
            'success': True,
            'config_dir': config.get_config_dir(),
            'files': config.list_cookie_files()
        })

    @app.route('/api/settings', methods=['POST'])
    def save_settings():
        """保存设置"""
        data = request.get_json(silent=True) or {}

        try:
            # 保存下载目录：必须是 docker 镜像内可访问的目录（白名单前缀），避免填写宿主机无法访问的路径
            if 'save_directory' in data:
                save_dir = str(data['save_directory']).strip()
                if not save_dir:
                    return jsonify({'success': False, 'error': '保存目录不能为空'}), 400
                allowed = config.get_allowed_directories()
                if not any(save_dir == d or save_dir.startswith(d.rstrip('/') + '/') for d in allowed):
                    return jsonify({
                        'success': False,
                        'error': f'保存目录不可访问，请选择镜像内已挂载的目录：{", ".join(allowed)}'
                    }), 400
                config.set('download', 'save_directory', save_dir)

            # 保存最大并发数
            if 'max_concurrent_tasks' in data:
                max_concurrent = int(data['max_concurrent_tasks'])
                task_manager.update_max_concurrent_tasks(max_concurrent)

            # 保存 cookies 文件
            if 'cookies_file' in data:
                config.set('cookies', 'cookies_file', data['cookies_file'])

            # 保存转换为MP4选项
            if 'convert_to_mp4' in data:
                config.set_convert_to_mp4(bool(data['convert_to_mp4']))

            # 保存可选请求头（防盗链站点用）
            if 'user_agent' in data:
                config.set_user_agent(data['user_agent'])
            if 'referer' in data:
                config.set_referer(data['referer'])

            # 自动检查开关：只影响「是否每天提示新版本」，不会自动安装
            if 'ytdlp_auto_check' in data:
                value = data['ytdlp_auto_check']
                config.set_ytdlp_auto_check(value in (True, 1, '1', 'true', 'True'))

            logger.info("Web 端设置已保存")

            return jsonify({
                'success': True,
                'message': '设置已保存'
            })
        except Exception as e:
            logger.error(f"保存设置失败: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    @app.route('/api/settings/reset', methods=['POST'])
    def reset_settings():
        """重置设置"""
        try:
            config.reset_to_default()
            logger.info("Web 端设置已重置")
            
            return jsonify({
                'success': True,
                'message': '设置已重置为默认值'
            })
        except Exception as e:
            logger.error(f"重置设置失败: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    @app.route('/api/logs', methods=['GET'])
    def get_logs():
        """获取日志（最后 100 行，从文件尾部读取，避免全量载入内存）"""
        try:
            log_file = logger.log_file if hasattr(logger, 'log_file') else 'logs/xlvideo.log'
            lines = []
            # 从文件末尾向前读取，最多取 100 行
            with open(log_file, 'rb') as f:
                f.seek(0, os.SEEK_END)
                file_size = f.tell()
                block_size = 8192
                data = b''
                while file_size > 0 and len(lines) < 100:
                    read_size = min(block_size, file_size)
                    f.seek(file_size - read_size)
                    block = f.read(read_size)
                    data = block + data
                    file_size -= read_size
                    lines = data.split(b'\n')
                lines = lines[-100:] if len(lines) > 100 else lines
            log_content = b'\n'.join(lines).decode('utf-8', errors='replace')
            
            return jsonify({
                'success': True,
                'logs': log_content
            })
        except Exception as e:
            logger.error(f"读取日志失败: {str(e)}")
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
    
    # ==================== 文件管理（批量重命名）====================

    @app.route('/api/files/list', methods=['GET'])
    def list_files():
        """列出指定目录下的子目录和文件"""
        req_path = request.args.get('path', '').strip()
        allowed = config.get_allowed_directories()
        try:
            if not req_path:
                return jsonify(list_root_directories(allowed))
            return jsonify(list_directory(req_path, allowed))
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status

    @app.route('/api/files/rename', methods=['POST'])
    def rename_single_file_route():
        """单文件重命名 — 文件名与扩展名分开编辑"""
        data = request.get_json(silent=True) or {}
        try:
            result = rename_single_file(
                data.get('path'), data.get('new_base'), data.get('new_ext'),
                config.get_allowed_directories(),
            )
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status
        logger.info(f"重命名: {os.path.basename(result['old_path'])} -> {result['new_name']}")
        return jsonify(result)

    @app.route('/api/files/batch-rename', methods=['POST'])
    def batch_rename_files():
        """
        批量重命名 — 支持 7 种模式
        Body: { mode, files: [path...], params: {...}, preview: bool }
        """
        data = request.get_json(silent=True) or {}
        try:
            result = batch_rename(
                data.get('files', []), data.get('mode', ''), data.get('params', {}),
                config.get_allowed_directories(), preview_only=data.get('preview', False),
            )
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status
        if result.get('success') and 'renamed' in result:
            logger.info(
                f"批量重命名完成: {len(result['renamed'])} 成功, "
                f"{len(result['errors'])} 失败, 模式={data.get('mode')}"
            )
        return jsonify(result)

    # ==================== 视频剪辑（批量裁剪 + 软字幕）====================

    @app.route('/api/clip/preview', methods=['POST'])
    def clip_preview():
        """预检剪辑参数：校验时长、裁剪秒数、查找同名字幕"""
        data = request.get_json(silent=True) or {}
        try:
            result = preview_clip_tasks(
                data.get('items', []), data, clip_manager.processor,
                config.get_allowed_directories(),
            )
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status
        return jsonify(result)

    @app.route('/api/clip/tasks', methods=['POST'])
    def clip_add_tasks():
        """批量提交剪辑任务"""
        data = request.get_json(silent=True) or {}
        try:
            result = add_clip_tasks(
                data.get('items', []), data, clip_manager,
                config.get_allowed_directories(), clip_manager.processor,
            )
        except ServiceError as exc:
            return jsonify({'success': False, 'error': exc.message}), exc.status
        return jsonify(result)

    @app.route('/api/clip/tasks', methods=['GET'])
    def clip_get_tasks():
        """查询剪辑任务列表"""
        tasks = clip_manager.get_all_tasks()
        return jsonify({'success': True, 'tasks': [t.to_dict() for t in tasks]})

    @app.route('/api/clip/tasks/<int:task_id>/cancel', methods=['POST'])
    def clip_cancel_task(task_id):
        """取消剪辑任务"""
        ok = clip_manager.cancel_task(task_id)
        if not ok:
            return jsonify({'success': False, 'error': '任务不存在或已结束，无法取消'}), 400
        return jsonify({'success': True, 'message': f'任务 {task_id} 已取消'})

    @app.route('/api/clip/tasks/clear-completed', methods=['POST'])
    def clip_clear_completed():
        """清除已完成的剪辑任务记录"""
        removed = clip_manager.clear_completed()
        return jsonify({'success': True, 'removed': removed})

    @app.route('/api/tools/status', methods=['GET'])
    def tools_status():
        """ffmpeg/ffprobe 状态。默认只读内存缓存；?refresh=1 时执行一次真实探测"""
        # 手动重新检测 / 页面首次加载使用 refresh=1；3 秒轮询走普通请求，不起子进程
        state = tools_manager.detect() if request.args.get('refresh') == '1' else tools_manager.snapshot()
        return jsonify({'success': True, **state})

    @app.route('/api/tools/install', methods=['POST'])
    def tools_install():
        """发起 ffmpeg/ffprobe 运行时安装（单飞：重复点击返回当前进度）

        可选 body.mirror：用户在界面选择的镜像前缀，非空时作为唯一下载源。
        """
        data = request.get_json(silent=True) or {}
        mirror = str(data.get('mirror') or '').strip()
        state = tools_manager.install(mirror=mirror)
        if state['status'] == 'error' and not tools_manager.can_install:
            return jsonify({'success': False, 'error': state['error'], **state}), 400
        return jsonify({'success': True, **state})

    @app.route('/api/tools/cancel', methods=['POST'])
    def tools_cancel():
        """取消正在进行的 ffmpeg 下载"""
        state = tools_manager.cancel()
        if state['status'] not in ('downloading', 'cancelling', 'cancelled'):
            return jsonify({'success': False, 'error': '当前没有正在进行的下载', **state}), 400
        return jsonify({'success': True, **state})

    # ==================== yt-dlp 更新 ====================

    @app.route('/api/ytdlp/status', methods=['GET'])
    def ytdlp_status():
        """下载器状态。?check=1 强制检查更新，否则按每日一次的节奏自动检查。"""
        if request.args.get('check') == '1':
            ytdlp_manager.check_async()
        else:
            ytdlp_manager.maybe_check_async()
        return jsonify({'success': True, **ytdlp_manager.snapshot()})

    @app.route('/api/ytdlp/check', methods=['POST'])
    def ytdlp_check():
        """手动检查 yt-dlp 最新版本（后台执行，前端轮询状态）"""
        return jsonify({'success': True, **ytdlp_manager.check_async()})

    @app.route('/api/ytdlp/update', methods=['POST'])
    def ytdlp_update():
        """下载并安装最新版 yt-dlp（后台执行，只影响新任务）"""
        state = ytdlp_manager.update_async()
        if state.get('status') == 'error' and not state.get('busy'):
            return jsonify({'success': False, 'error': state.get('error'), **state}), 400
        return jsonify({'success': True, **state})

    @app.route('/api/ytdlp/rollback', methods=['POST'])
    def ytdlp_rollback():
        """回滚到上一个备份版本"""
        state = ytdlp_manager.rollback_async()
        if state.get('status') == 'error' and not state.get('can_rollback'):
            return jsonify({'success': False, **state}), 400
        return jsonify({'success': True, **state})

    return app


def main():
    """主函数"""
    app = create_app()
    # 默认只监听本机，避免局域网内无鉴权访问；部署到公网/局域网时用 XLVIDEO_HOST 覆盖
    host = os.getenv('XLVIDEO_HOST', '127.0.0.1')
    port = int(os.getenv('XLVIDEO_PORT', '5000'))
    app.run(host=host, port=port, debug=False)


if __name__ == '__main__':
    main()
