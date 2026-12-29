# ANANTA botini 24/7 serverga ko‘chirish

Windows’dagi bot papkangiz hozirgi nashr tarixi va avtomatik nashr sozlamasini saqlaydi. Shu baza Railway xizmatining `/data/news.db` manziliga ko‘chiriladi.

## Railway’da xizmatni tayyorlash

1. Ushbu yangilangan loyiha fayllarini yangi yoki mavjud **yopiq** GitHub repozitoriysiga joylang. `.env` va SQLite nusxasi maxfiy.
2. Railway’da shu repozitoriydan bitta xizmat yarating. Repozitoriy ildizida `Dockerfile` turishi kerak. **Volumes** bo‘limida `/data` manziliga doimiy disk ulang. **Serverless** sozlamasini o‘chiq qoldiring va xizmat nusxalari sonini **1** qilib belgilang. Healthcheck manzili sifatida `/healthz` dan foydalaning.
3. Quyidagi qiymatlarni Railway’ning **Variables** bo‘limiga kiriting. Telegram tokeni va Gemini kalitini o‘zingizning kompyuteringizdagi `.env` faylidan oling.

| O‘zgaruvchi | Qiymati |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Mavjud Telegram bot tokeni |
| `TELEGRAM_ADMIN_ID` | Mavjud Telegram administrator ID’si |
| `GEMINI_API_KEY` | Mavjud Google Gemini kaliti |
| `ANANTA_TELEGRAM_CHANNEL` | `@AnantaUzNews` |
| `DB_PATH` | `/data/news.db` |
| `ANANTA_WORKER_ENABLED` | Ko‘chirish tugaguncha `0` |
| `ANANTA_MIRROR_TO_SITE` | `1` |
| `ANANTA_SITE_ORIGIN` | `https://ananta-uz-nova-city.rhythmicbutterfly64.chatgpt.site` |

## Windows’da baza nusxasini olish

Yangi paketdan **backup_db.py** faylini Windows’dagi ishlayotgan **bot.py** yoniga nusxalang. Botni **Ctrl+C** bilan to‘xtating. PowerShell’da o‘sha papkadan quyidagi buyruqni ishga tushiring.

```powershell
py -3 .\backup_db.py
```

Nusxa `backups\news.db` manzilida yaratiladi. Buyruq SQLite’ning backup mexanizmidan foydalanadi va nusxani tekshiradi. Yangi nusxani boshqa nom bilan saqlash uchun `--output` ishlating.

```powershell
py -3 .\backup_db.py --output .\backups\news-latest.db
```

## Bazani diskka yuklash va botni yoqish

Railway CLI’da o‘sha xizmatni tanlab, volume ro‘yxatidan kerakli diskni aniqlang. Buyruqni Windows’dagi `backups/news.db` fayli joylashgan loyiha papkasidan bajaring. Agar CLI so‘rasa, yuqorida ulangan volume’ni tanlang.

```powershell
railway volume list
railway volume files upload .\backups\news.db /news.db
railway volume files list /
```

Volume ichidagi `/news.db` konteynerda `/data/news.db` bo‘ladi. Yuklangan fayl ro‘yxatda ko‘ringach, Railway Variables’da `ANANTA_WORKER_ENABLED` qiymatini `1` qilib deploy qiling. Windows’dagi nusxani o‘chiq qoldiring. Bir token bilan ikkita jarayon bir vaqtda yangi Telegram xabarlarini o‘qisa, Telegram `HTTP 409` qaytarishi mumkin.

Botga shaxsiy chatdan `/auto ananta status` yuboring va Railway loglarida kanal hamda manbalarni tekshiring. Avtomatik nashr holati eski SQLite bazasida saqlanadi.

## Saytga yangilik berish

`ANANTA_MIRROR_TO_SITE=1` bo‘lsa, Telegram nashri tasdiqlangan ANANTA postining matni sayt bazasiga ham yoziladi. Xizmat uchun HTTPS domen yaratilgach, uning `/news.json` manzili Telegram orqali tasdiqlangan sayt postlarini beradi. Javob `posts` ro‘yxatidan iborat. Har bir postda `id`, `title`, `body`, `date` va `sources` maydonlari bor.

`/healthz` xizmat javob berayotganini ko‘rsatadi. `startup_mode` qiymati `setup` bo‘lsa bot ko‘chirish rejimida, `worker` bo‘lsa ishga tushirish rejimida. Botning Telegram bilan jonli ulanishini shaxsiy chatdagi javob va xizmat logi orqali tekshiring.

Hozirgi ANANTA UZ · Nova City saytiga shu HTTPS feed manzilini ulash Railway domeni tayyor bo‘lganda amalga oshiriladi. Saytning mavjud avtomatik yangiliklari va tahririyat matnlari bilan birlashtirishda manba havolasi bo‘yicha takrorlar olib tashlanadi.

[Volumes](https://docs.railway.com/volumes) · [Volume fayllarini yuklash](https://docs.railway.com/cli/volume#upload-a-file-to-a-volume) · [Variables](https://docs.railway.com/guides/variables) · [Railway tariflari](https://docs.railway.com/pricing)
