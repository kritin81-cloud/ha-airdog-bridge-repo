# Airdog Purifier MQTT Bridge (Home Assistant Add-on)

ตัวเชื่อม (reverse-engineered จากแอป "Airdog X" / com.beiangtech.cleaner)
ระหว่างเครื่องฟอกอากาศ Airdog/Beiang กับ Home Assistant ผ่าน MQTT Discovery
ทำให้ขึ้นเป็น Fan entity (เปิด/ปิด, auto/sleep) + sensor PM2.5 / อุณหภูมิ /
ความชื้น / ฟอร์มาลดีไฮด์ / แบตเตอรี่ อัตโนมัติ

## ก่อนติดตั้ง

1. ติดตั้ง **Mosquitto broker** ก่อน: Settings → Add-ons → Add-on Store →
   ค้นหา "Mosquitto broker" → Install → Start
2. ไปที่ Settings → Devices & Services → Add Integration → ค้นหา **MQTT**
   → เลือก "Use the official Mosquitto broker add-on" (ถ้ายังไม่มี
   MQTT integration อยู่แล้ว)

## ติดตั้ง add-on ตัวนี้ (local add-on)

1. เปิดใช้งาน **Samba share** หรือ **SSH & Terminal** add-on บน HA ของคุณ
   (เพื่อให้เข้าถึงโฟลเดอร์ `/addons` ได้)
2. คัดลอกโฟลเดอร์ `airdog_mqtt_bridge` ทั้งโฟลเดอร์ (ทุกไฟล์ในนี้) ไปไว้ที่
   `/addons/airdog_mqtt_bridge/` บนเครื่อง Home Assistant
   (ผ่าน Samba: `\\homeassistant\addons\airdog_mqtt_bridge\`)
3. ไปที่ Settings → Add-ons → Add-on Store → มุมขวาบน กด ⋮ →
   **Check for updates** (หรือรีโหลดหน้า) จะเห็นหมวด **Local add-ons**
   โผล่ "Airdog Purifier MQTT Bridge" ขึ้นมา
4. กด Install

## ตั้งค่า (แท็บ Configuration ของ add-on)

```yaml
airdog_login: "เบอร์โทร/อีเมลที่ใช้ล็อกอินแอป Airdog X"
airdog_password: "รหัสผ่านเดียวกับที่ใช้ในแอป"
airdog_region: "cn"        # หรือ "abroad" ถ้าสมัครแอปเวอร์ชันต่างประเทศ
mqtt_host: "core-mosquitto"
mqtt_port: 1883
mqtt_user: ""              # ใส่ถ้า Mosquitto ตั้ง user/pass ไว้
mqtt_password: ""
poll_interval: 30
```

กด **Save** แล้วไปแท็บ **Info** กด **Start** จากนั้นเปิด **Log** ดูว่า
login สำเร็จ และเจอเครื่อง (`Found purifier: ...`) หรือไม่

ถ้าสำเร็จ หลังเริ่มรันไม่กี่วินาที จะมี entity ใหม่โผล่ใน
Settings → Devices & Services → MQTT → "Airdog ..." โดยอัตโนมัติ

## ถ้าสั่งเปิด/ปิดแล้วเครื่องไม่ตอบสนอง

ฝั่งแอปต้นฉบับเขียนโค้ดไม่สม่ำเสมอว่าใช้ `userId` หรือ `userNo` ในการ
ระบุ topic สั่งงาน (ทั้งสองค่าปกติจะเท่ากัน แต่ไม่การันตี 100%)
เปิดไฟล์ `airdog_bridge.py` แล้วหาบรรทัด:

```python
CMD_ID_FIELD = "userId"
```

ลองเปลี่ยนเป็น `"userNo"` แล้ว restart add-on ดูอีกครั้ง พร้อมเปิด Log
ดูว่า publish ไป topic ไหน (`-> purifier/app/switch/... {...}`)

## หมายเหตุด้านความปลอดภัย/ความเป็นเจ้าของ

- สคริปต์นี้ใช้ **บัญชีผู้ใช้ของคุณเอง** ล็อกอินเข้า cloud ของผู้ผลิต
  เหมือนที่แอปทำทุกประการ ไม่ได้เจาะระบบหรือข้ามการยืนยันตัวตนใดๆ
- MQTT broker ของผู้ผลิต (`mqtt.beiangkeji.com`) เป็น broker กลางที่ผู้ใช้
  ทุกคนเชื่อมต่ออยู่ (เหมือนตอนใช้แอป) ไม่ใช่ broker ส่วนตัวของคุณ
- หากผู้ผลิตเปลี่ยน API/credential ในแอปเวอร์ชันใหม่ สคริปต์นี้อาจต้อง
  อัปเดตตาม
