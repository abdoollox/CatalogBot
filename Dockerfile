# Python'ning rasmiy yengil versiyasini yuklab olish
FROM python:3.11-slim

# Server ichida /app degan ishchi papka yaratish
WORKDIR /app

# Kutubxonalar ro'yxatini serverga ko'chirish va o'rnatish
COPY requirements.txt .
# Server interneti ba'zan uziladi: pip 15 soniyada voz kechib, "paket yo'q" deb yiqilardi
RUN pip install --no-cache-dir --default-timeout=60 --retries 10 -r requirements.txt

# Qolgan barcha kodlarni serverga ko'chirish
COPY . .

# Xotira (glibc): oqimlar uchun ko'pi bilan 2 ta arena, 256 KB dan katta bo'sh joy tizimga qaytariladi. MALLOC_MMAP_THRESHOLD_
# ataylab qo'yilmagan: har video bo'lagini alohida ajratish protsessorni band qiladi
ENV MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=262144

# Botni ishga tushirish buyrug'i (main.py o'rniga o'zingizning asosiy faylingiz nomini yozing)
CMD ["python", "main.py"]