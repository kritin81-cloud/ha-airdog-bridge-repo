# Airdog Bridge Add-ons (Home Assistant Add-on Repository)

Repository นี้มี add-on เดียว: **Airdog Purifier MQTT Bridge**
(ดูรายละเอียดเต็มใน `airdog_mqtt_bridge/README.md`)

## วิธีติดตั้งใน Home Assistant

1. อัปโหลดโฟลเดอร์นี้ทั้งหมดขึ้น GitHub (ดูขั้นตอนด้านล่าง ถ้ายังไม่เคยทำ)
2. ใน Home Assistant: Settings → Add-ons → Add-on Store →
   มุมขวาบน กด ⋮ → **Repositories**
3. วาง URL ของ repo GitHub คุณ เช่น
   `https://github.com/YOUR_USERNAME/YOUR_REPO_NAME`
   แล้วกด **Add**
4. ปิดหน้าต่าง แล้ว reload หน้า Add-on Store จะเห็นหมวดใหม่
   ชื่อ **"Airdog Bridge Add-ons"** โผล่มาพร้อม add-on
   **"Airdog Purifier MQTT Bridge"** ให้กด Install ได้เลย

## วิธีอัปโหลดขึ้น GitHub แบบไม่ต้องใช้ git (ผ่านเว็บ)

1. ไปที่ https://github.com/new สร้าง repository ใหม่ (ตั้งเป็น **Public**
   จะง่ายที่สุด ไม่ต้อง config token ใดๆ) ตั้งชื่อ เช่น `ha-airdog-bridge`
2. หลังสร้างเสร็จ จะมีปุ่ม **"uploading an existing file"** ให้กด
3. ลาก-วางไฟล์/โฟลเดอร์ทั้งหมดจากในนี้ (รวม `repository.yaml` และ
   โฟลเดอร์ `airdog_mqtt_bridge/` ทั้งโฟลเดอร์) เข้าไป
   (ถ้า GitHub ไม่ยอมลากทั้งโฟลเดอร์ ให้กด "choose your files"
   แล้วเลือกไฟล์ทีละไฟล์แทน โดยต้องสร้าง path
   `airdog_mqtt_bridge/config.yaml` ไว้ให้ถูกต้อง)
4. กด **Commit changes**
5. แก้ `repository.yaml` ให้ `url:` ตรงกับ repo จริงของคุณ (เช่น
   `https://github.com/yourname/ha-airdog-bridge`) — แก้ตรงบนเว็บ GitHub
   ได้เลย (กดไฟล์ → ไอคอนดินสอ → แก้ → Commit)
6. กลับไปทำตาม "วิธีติดตั้งใน Home Assistant" ด้านบน
