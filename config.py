import re

from config_loader import config

DEFAULT_ORIGIN = "https://jw.shiep.edu.cn"


def eams_origin(settings):
    """Only the local integration fixture may override the campus endpoint."""
    origin = settings.get("EAMS_ORIGIN", DEFAULT_ORIGIN)
    if origin != DEFAULT_ORIGIN and not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", origin):
        raise ValueError("EAMS_ORIGIN must point to the local demo server")
    return origin


origin = eams_origin(config)
elect_url = f"{origin}/eams/stdElectCourse"
url = f"{elect_url}!batchOperator.action"


def request_headers(origin):
    return {
        "Accept": "text/html, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Connection": "keep-alive",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Cache-Control": "no-cache",
        "Origin": origin,
        "Referer": f"{origin}/eams/stdElectCourse!defaultPage.action",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
        "X-Requested-With": "XMLHttpRequest",
    }


headers = request_headers(origin)

data = {
    "optype": "true",
    "operator0": "???:true:0",
}

failed_words = ["上限", "已满", "已达", "已经达到", "冲突"]

error_words = ["失败", "错误", "fail", "error", "503", "过快点击"]
