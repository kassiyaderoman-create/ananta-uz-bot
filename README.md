# ANANTA UZ · sayt, tahririyat va yangiliklar boti

Bitta dasturdan bir nechta o‘yin va Telegram kanalini yuritish mumkin. ANANTA uchun rasmiy sayt, rasmiy YouTube va Steam manbalari kiritilgan. Bot yangi e’lonlarni yig‘adi, bir xil havolalarni va o‘xshash xabarlarni birlashtiradi, o‘zbekcha post tayyorlaydi va tanlangan kanalga yuboradi.

Botni Windows’dan 24/7 serverga ko‘chirish uchun [RAILWAY-UZ.md](RAILWAY-UZ.md) yo‘riqnomasidan foydalaning.

## Sayt va tahririyat paneli

Saytning dastlabki ko‘rinishini `site/index.html` faylini brauzerda ochib ko‘rish mumkin. Yangiliklarni boshqarish uchun Python panelini ishga tushiring.

```powershell
Copy-Item .env.example .env
notepad .env
py -3 studio.py
```

`.env` faylida `STUDIO_PASSWORD` ga o‘zingiz tanlagan parolni yozing. Mavjud `.env` faylingiz bo‘lsa, uni ko‘chirish buyrug‘ini takrorlamang, `STUDIO_PASSWORD` satrini qo‘shing.

- Sayt — http://127.0.0.1:8787/
- Tahririyat — http://127.0.0.1:8787/admin
- Port band bo‘lsa — `py -3 studio.py --port 8790`.

Panelda o‘yin va nashr holati bo‘yicha filtrlash, qo‘lda qoralama yaratish, tahrirlash, Telegram’ga yuborish va ANANTA UZ saytiga chiqarish mumkin. Saytga chiqqan matnning nusxasi saqlanadi. Keyin qoralamani tahrirlasangiz, saytni yangilash uchun **Saytdagi matnni yangilash** tugmasini bosing. **Media matnlari** qisqa video ssenariysi va platformalar uchun matn variantlarini beradi. **Hafta yakuni** oxirgi yetti kunda saytga yoki Telegram’ga chiqqan eng so‘nggi yangiliklardan ko‘pi bilan 10 tasini yig‘adi.

Telegram va avtomatik manba yig‘ish uchun quyidagi bot sozlamalaridan foydalaning. Sayt, panel va bot bir xil `DB_PATH` qiymati orqali o‘sha SQLite faylni ishlatadi. Bot va panelni ikkita terminalda ishlatish mumkin. v1 bazasini davom ettirish uchun v1 jarayoni to‘xtatilgach, uning `data/news.db` faylini yangi loyiha ichidagi shu manzilga ko‘chiring yoki `DB_PATH` ga mavjud bazaning to‘liq yo‘lini yozing.

### Ochiq saytni Netlify yoki Vercel uchun eksport qilish

```powershell
py -3 studio.py --export dist
```

Hostingga `dist` papkasini joylang. Eksportga ochiq sahifa, uning statik fayllari va ANANTA UZ saytiga chiqarilgan yangiliklar kiradi. Mahalliy panel `127.0.0.1` da ishlaydi. Yangi postni ommaviy saytda ko‘rsatish uchun qayta eksport qiling va yangilangan `dist` papkasini qayta joylang.

## Windows’da ishga tushirish

Python 3.11 yoki yangiroq versiya yetarli. Tashqi Python paketlari kerak emas. VS Code PowerShell terminalini ZIP ichidagi ANANTA-UZ-Post-Bot papkasida oching.

1. Internetga ulanish va manbalarni tekshiring. Bu buyruq uchun token va API kaliti kerak emas.

   ```powershell
   py -3 bot.py --check
   ```

2. Telegram’dagi [@BotFather](https://t.me/BotFather) orqali yangi bot oching. Botni kanalingizga administrator qilib, **post yuborish** huquqini bering. `settings.json` ichida `ananta` uchun `telegram_channel` qiymatini kanalning haqiqiy `@username` manziliga almashtiring. Yopiq kanal uchun raqamli kanal ID ishlatiladi.

3. Sozlama faylini yarating va `TELEGRAM_BOT_TOKEN` ni kiriting. `.env` fayli maxfiy sozlamalar uchun mo‘ljallangan va Git’dan chiqarilgan.

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   py -3 bot.py --find-admin
   ```

   Yangi botga shaxsiy chatdan `/id` yuboring. Terminaldagi `TELEGRAM_ADMIN_ID=...` qatorini `.env` fayliga kiriting. Bu sozlamaga bot qoralamalarini qabul qiladigan shaxsiy Telegram ID yoziladi.

4. Tayyor o‘zbekcha xulosalar uchun `.env` fayliga `GEMINI_API_KEY` yozing. Bot AI xizmatiga yangilik sarlavhasi va qisqa manba matnini yuboradi. OpenAI ulanishi uchun `OPENAI_API_KEY` ishlatiladi. Kalitsiz rejim manbalarni yig‘adi va asl sarlavhali qoralama beradi.

5. Botni boshlang.

   ```powershell
   py -3 bot.py
   ```

Linux’da `py -3` o‘rniga `python3` ishlating. Bot ishlayotgan paytda manbalar har 30 daqiqada tekshiriladi. Dastlabki muvaffaqiyatli tekshiruvdagi xabarlar hisobga olinadi va qoralamalar navbatiga tushmaydi. Sinov uchun botga avval kanalda chiqmagan havolani `/link` orqali yuboring yoki kerakli rasmiy yangilikka qisqa izoh qo‘shing. 24/7 ishlash uchun botni Python jarayonini doimiy ishlata oladigan serverda saqlang. `data/` papkasi qayta ishga tushganda ham saqlanishi kerak.

## Telegram’dan boshqarish

| Buyruq | Vazifasi |
| --- | --- |
| `/pending` | Qoralama va yuborish holati noaniq bo‘lgan postlar |
| `/link ananta https://...` | Tanish manba havolasidan qoralama |
| `/link ananta https://... \| izoh` | Bot avtomatik o‘qiy olmaydigan manbaga qisqa mazmun qo‘shish |
| `/edit 7 yangi matn` | 7-qoralamani Telegram ichida tahrirlash |
| `/format 7` | Instagram Reels/TikTok matni, YouTube Shorts sarlavhasi va tavsifi, X uchun qisqa variant |
| `/auto ananta on` | ANANTA rasmiy sayti, YouTube va Steam yangiliklaridan mos postlarni avtomatik joylash |
| `/auto ananta status` | Avtomatik nashr holati va yoqilgan manbalar |
| `/auto ananta off` | Avtomatik nashrni to‘xtatish va yangi qoralamalarni tasdiqlashga yuborish |
| Rasm yoki video izohida `/media 7` | Biriktirmani 7-qoralamaga qo‘shish |
| `/media 7 off` | 7-qoralamani matnli postga o‘tkazish |
| `/resolve 7 posted` | Kanalda chiqqani tekshirilgan postni yuborilgan sifatida qayd etish |
| `/resolve 7 retry` | Kanalda yo‘qligi tekshirilgan postni qoralamaga qaytarish |

Qoralamadan **Joylash**, **Tahrirlash** yoki **O‘tkazish** tugmasi orqali foydalaning. `/auto ananta on` sozlamasi bot qayta ishga tushganda ham saqlanadi. Nashr kanali `settings.json` faylidan olinadi. O‘zbekcha matn muvaffaqiyatli yozilgach, mos rasmiy post avtomatik chiqadi. Chiqish sanasi, narx, kod, sovg‘a yoki playtestga oid kalit so‘zlar aniqlansa, post tasdiqlashga yuboriladi.

Telegram postlari qalin sarlavha, kursiv eslatma va mavzuga mos belgilar bilan chiqadi. Rasmiy ANANTA maqolasidagi mos rasm yoki YouTube video muqovasi avtomatik tanlanadi. Treyler postida YouTube havolasi beriladi. Tasdiq kutayotgan qoralama uchun botga Telegram’dagi **rasm** yoki **video** sifatida fayl yuboring va izohga `/media 7` shaklida qoralama raqamini yozing. Biriktirma qo‘shilgach **Joylash** tugmasini bosing. Telegram rasm va video izohlarini 1024 belgigacha qabul qiladi. Uzun matnni `/edit` orqali qisqartirish mumkin.

PowerShell’dan Telegram Bot API ulanishini tekshirish va avtomatik nashrni yoqish mumkin.

```powershell
py -3 bot.py --check-telegram
py -3 bot.py --auto on
py -3 bot.py
```

`--check-telegram` bot nomini qaytaradi. Bot tarmoq xatosida so‘rov nomini va aniqlangan sababni terminalga yozadi. Telegram so‘rovi uzoq kutishda uzilsa, bot besh daqiqa davomida har so‘rovda besh soniyagacha kutadi va keyin odatiy rejimga qaytadi.

## Boshqa o‘yin qo‘shish

`settings.json` faylining `games` bo‘limida yangi identifikator oching. Quyidagi qiymatlar sozlama shaklini ko‘rsatadi. Kanal nomini va manbalarni o‘zingizning ishlaydigan manzillaringizga almashtiring.

```json
"another-game": {
  "name": "Boshqa o‘yin",
  "telegram_channel": "@your_channel",
  "auto_publish_sources": [],
  "trusted_link_hosts": [],
  "sources": [
    {
      "id": "game-official-steam",
      "type": "steam",
      "app_id": 123456,
      "label": "O‘yinning Steam yangiliklari"
    }
  ]
}
```

- `steam` — `app_id` orqali o‘qiydi. Steam qaytargan tashqi maqolalar chiqarib tashlanadi.
- `feed` — `url` orqali RSS 2.0 yoki Atom oqimini o‘qiydi. YouTube kanalining video oqimi ham Atom formatida.
- `news_html` — `url`, `link_class` va `title_class` qiymatlari orqali yangilik kartalarini o‘qiydi. `description_class` ixtiyoriy. JavaScript orqali yuklanadigan sahifalar uchun mos RSS/API yoki alohida manba moduli kerak bo‘ladi.
- `trusted_link_hosts` — bot shaxsiy chatda yuborilgan havolalarni qaysi HTTPS domenlardan o‘qishi mumkinligi. Tashqi havola uchun `/link ... | izoh` ishlatish mumkin. Bu holda bot URL’ga so‘rov yubormasdan berilgan izoh asosida ishlaydi.

## Nashr va sinov

Telegram’dan tashqari platformalar uchun bot matn variantlarini chiqaradi. Media yaratish, akkaunt ulash va o‘sha platformalarning nashr API’lari alohida integratsiya talab qiladi.

Avtomatik test buyrug‘i

```powershell
py -3 -m unittest -v
```

Manba tekshiruvi buyrug‘i

```powershell
py -3 bot.py --check
```
