"""Uzoq ishlar uchun alohida oqimlar (2026-12-31).

asyncio.to_thread ning umumiy hovuzi serverda atigi 5 oqim (1 protsessor) va hamma baza so'rovlari shundan o'tadi. Google
jadvalga bitta yozuv ~6 soniya, rasm yasash yoki diskdan video o'qish ham shu navbatda tursa, baza so'rovlari ularni kutib
qolardi (va aksincha). Umumiy hovuz endi faqat bazaga; uzoq ishlar o'z oqimida:

    await hphovuz.ishga(hphovuz.RASM, hpxat.ensure, uid, ism, til)
"""
import asyncio
import functools
from concurrent.futures import ThreadPoolExecutor

SHEETS = ThreadPoolExecutor(1, thread_name_prefix="sheets")    # bitta: yozuvlar tartibi ham saqlanadi
VIDEO = ThreadPoolExecutor(2, thread_name_prefix="video")
RASM = ThreadPoolExecutor(1, thread_name_prefix="rasm")


async def ishga(hovuz, fn, *args, **kw):
    """asyncio.to_thread kabi, lekin berilgan hovuzda."""
    return await asyncio.get_running_loop().run_in_executor(hovuz, functools.partial(fn, *args, **kw))


def xotirani_qaytar():
    """Bo'shatilgan xotirani tizimga qaytaradi (glibc bo'sh joyni o'zida ushlab qolmasin).
    Ishlamasa (musl yoki boshqa libc) jim o'tamiz - bu optimallashtirish, ishning sharti emas."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass
