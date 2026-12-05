# Rasova: User Manual

### A plain-English guide to running your restaurant on Rasova

---

## Table of Contents

1. [Welcome](#1-welcome)
2. [Logging In](#2-logging-in)
3. [For Owners & Managers](#3-for-owners--managers)
4. [For Cashiers (QSR / Counter)](#4-for-cashiers-qsr--counter)
5. [For Waiters (Fine Dining)](#5-for-waiters-fine-dining)
6. [For Kitchen Staff](#6-for-kitchen-staff)
7. [Customer Self-Ordering (QR Menu)](#7-customer-self-ordering-qr-menu)
8. [Inventory Basics](#8-inventory-basics)
9. [Reports & End of Day](#9-reports--end-of-day)
10. [When Things Go Wrong](#10-when-things-go-wrong)
11. [If Your Restaurant Runs on a Rasova Box](#11-if-your-restaurant-runs-on-a-rasova-box)
12. [Glossary](#12-glossary)

---

## 1. Welcome

Rasova is the software that runs your restaurant's day-to-day: taking orders, sending them to the kitchen, printing bills, tracking stock, and telling you at the end of the night exactly how much money came in.

You don't need to know anything technical to use it. This manual is written for the people actually working the floor and the counter, not developers.

Every screen in Rasova is built around one rule: **big buttons, plain words, nothing hidden.** If something feels confusing, that's a mistake in the software, not something you're missing.

---

## 2. Logging In

- Go to your restaurant's Rasova web address (given to you when your account was set up).
- Enter your **username** (not your email) and your password.
- Type your username in **lowercase**, exactly as it was given to you. Logins are case-sensitive, so `Vishal` and `vishal` are treated as different usernames.

**What you see after logging in depends on your role:**

| Role | What they see |
|---|---|
| **Owner** | Everything: reports, staff, setup, all outlets |
| **Manager** | Almost everything, except a few owner-only settings |
| **Cashier** | Billing, payments, cash register |
| **Waiter** | Tables, orders, kitchen status |
| **Chef** | Kitchen display only |

If you try to open a page that isn't meant for your role, Rasova will simply take you back to your own dashboard. Nothing breaks, nothing is exposed.

**Too many wrong passwords.** Five wrong passwords for one name from one place (a phone, or the restaurant's Wi-Fi) lock that name there for an hour. The login page says "Too many wrong passwords for this name. Try again after 10:42 pm, or ask the owner to unlock it." Only that name is locked: everyone else on the same Wi-Fi logs in as usual, and a typo of theirs still says "Invalid username or password." Twenty wrong passwords for one name within an hour, from anywhere, lock that name everywhere for the hour (someone is guessing it).

- **A staff member is locked:** the owner or a manager opens **Setup → Staff**, where the person shows "Locked until 10:42 pm", and presses **Unlock**. They can log in at once with the same password.
- **The owner is locked out of their own account:** wait until the time shown, or ask Rasova support, who can unlock the name on the server (`manage.py axes_reset_username <name>`).
- **"Too many tries from this network. Wait a minute."** means too many login attempts in one minute (ten for one name, or sixty from one place). Wait a minute and try again.

---

## 3. For Owners & Managers

### Setting Up Your Restaurant

The first time you log in, Rasova walks you through five short steps. The whole path, from a new account to the first
printed bill, is in [`NEW_RESTAURANT_SETUP.md`](NEW_RESTAURANT_SETUP.md).

1. **Restaurant info**: name, type, web address, address, phone, FSSAI, GST pricing and GSTIN (they print on bills).
2. **Menu**: photograph your paper menu (or choose a PDF) on the **AI Import** card and Rasova reads it; or choose a
   **Rasova menu file** (`.json`) on the same card and Rasova shows what it would add, one tap from loading; or load
   the sample menu; or type a section and its first dishes.
   Later, the Menu page's **More options** has the same AI import and **Menu File**, which also saves your whole menu
   as one file to load into another outlet (you see what it adds and changes first; nothing is removed).
3. **Staff**: create the first login for your team (see below for more).
4. **Tables**: create them in one go (8 tables named T1 to T8), or one by name.
5. **Payment methods**: turn on Cash, UPI (your UPI ID prints on bills) and/or Card.

Then **Setup, Printers**: type each printer's address, Save, and press **Test print**. Printing needs the Rasova print
agent on a Windows PC at the counter (or a Rasova box). On that PC, open **Setup, Printers**, press **Download the
setup** on **The counter PC**, and open the file: the card says "Collecting prints now" within a minute. More in
[`NEW_RESTAURANT_SETUP.md`](NEW_RESTAURANT_SETUP.md).

You can revisit any of these later from the **Setup** menu; nothing here is a one-time-only step.

### Adding Staff

Go to **Setup → Staff**. Fill in a username, password, role, and outlet, then click **Add Staff**. That's it: they can log in immediately.

### Unlocking a Staff Member

Someone locked out by wrong passwords shows **Locked until** and a time beside their name on **Setup → Staff**. Press **Unlock**: they can log in at once with the password they have. Owners and managers can unlock anyone on the staff list; owner accounts are not on it and cannot be unlocked here.

### Resetting a Staff Member's Password

If someone forgets their password or gets locked out after too many wrong attempts:

1. Go to **Setup → Staff**.
2. Find their name in the list and click **Reset Password**.
3. Type a new password (at least 8 characters) and confirm.

This also automatically clears any login lockout on their account, so there's nothing else to do afterward. You never need anyone's technical help for this.

### Removing a Staff Member

Click **Deactivate** next to their name instead of trying to delete them. Deactivating:

- Immediately blocks them from logging in, even if they're already logged in somewhere right now
- Keeps every order, shift, and cash-register record they were ever part of, exactly as it was
- Can be undone any time by clicking **Reactivate**

By default, the staff list only shows active team members. Tick **Show inactive** at the top of the list if you need to see former staff.

### Cash Registers (Shifts)

Before taking any payments, a cash register session needs to be open. Fine dining staff open one manually from **Shifts → Cash Sessions**. QSR/counter restaurants open one automatically the first time a payment is taken each day.

At the end of a shift, count the actual cash in the drawer and close the session. Rasova will show you the difference between what it expected and what you counted, so any shortfall is caught immediately, not days later.

### Offers and Happy Hours (Pubs and Bars)

Pub and bar outlets get an **Offers** screen at **Setup → Offers** (owners and managers only).

1. Click **New offer** and choose the kind: **Buy N, get M free**, **% off**, or **₹ off**.
2. Pick the dishes or categories it applies to, for example all pitchers.
3. Set when it runs, for example **5 PM to 8 PM, Monday to Thursday**. Leave the times empty and it runs all day on the days you pick.
4. Check the **Example bill** on the screen. It shows exactly what a guest would pay.
5. Click **Save offer**. The offer starts at its time on its own and stops on its own.

Good to know:

- A drink keeps the price it was ordered at. A pitcher ordered at 7:55 keeps its happy hour price even if the table pays at 9.
- A bill that has already been printed or paid never changes.
- To stop an offer for the night, click **Pause** next to it (or **Pause all** to stop every offer). To fix a mistake, click **Edit**; every change is kept in the offer's history.
- On the bill, offers show as their own line, so guests can see what they saved.

**Liquor on the bill:** in a pub outlet, food carries GST and liquor carries the state's VAT instead (0% in Karnataka at the bar). Both sit on the same bill, in separate blocks, and the GSTR-1 export keeps them apart for your accountant.

### Promos (Every Outlet)

A promo is a whole-bill discount you set up in advance, for example **₹200 off above ₹1,000** or **10% off with code HH10**. Make them at **Setup → Promos**. Cashiers then pick one on the bill screen; it needs no reason and no manager.

1. Give it a name, and a short code if you like. The bill prints the code (**Promo HH10**), or the name when there is no code.
2. Choose **% off** or **₹ flat off**, and a **minimum order** if you want one. A flat promo needs a minimum at least as big as itself, so it can never make a bill free.
3. Set dates and a **usage limit** if you want them. Dates follow your business day, so a promo "valid until Saturday" still works at 1 AM on Saturday night.

Good to know:

- **The minimum follows the bill.** If dishes are voided or made free and the bill drops below the minimum, the promo pauses: it stays on the bill, takes nothing off, and the bill screen says what it needs. Add dishes back and it applies again by itself.
- **Uses are bills.** A promo used on a bill counts once, however many times it is tapped. If the promo is taken off, replaced or the bill is cancelled, the use comes back.
- **Editing** (the pencil) changes the promo from now on. Bills that already have it keep what they got.
- **Who can change what:** the owner, every promo. A manager, only their own outlet's promos. A promo for every outlet is the owner's alone.
- The **Discount / Void Audit** report lists each promo with its paid bills and what it gave away. Every pub has it; other restaurants have it with the advanced reports. A report tab only shows when that report is switched on for your restaurant.

---

## 4. For Cashiers (QSR / Counter)

Every order gets a **token number** that starts again from 1 each day: walk-in orders show as **#12**, online orders as **O-12**. In QSR outlets, tap the order **Ready** when the food is handed over and the number moves to the Ready side of the Order Ready screen.

1. Tap items on the menu to add them to the current order.
2. Tap **Checkout**.
3. Choose the payment method and enter the amount.
4. Tap **Confirm & Print Slip**.

The screen automatically resets after a couple of seconds, ready for the next customer.

**Discounts on the bill screen:**

- **One dish:** tap the tag next to the dish, type the discount % and a reason, then **Apply**. Type 0 to take a dish's discount off.
- **The whole bill:** pick a promo from the list (no reason needed), or type a % or ₹ amount with a reason and tap **Apply**.
- Every discount you type needs a reason; it goes on the owner's Discount / Void Audit report. If the owner has set a staff discount limit, anything above it needs a manager.
- Once a dine-in bill has been printed, a single dish can't be discounted any more; use a discount on the whole bill instead.

**If the internet drops mid-service:** cash payments still work: a banner will tell you the payment was saved and will sync automatically the moment the connection comes back. UPI and card payments cannot be taken while offline, since those need to be verified with the bank or payment app in real time. Switch to cash for those customers until the connection returns.

---

## 5. For Waiters (Fine Dining)

1. Tap a table on the floor plan to open it.
2. Add items, then tap **Send to Kitchen**.
3. Watch the item status change from *Preparing* to *Ready*: that's your cue to serve it.
4. Tap **Serve** once the food is delivered to the table.
5. When the table is ready to pay, generate the bill and hand it to the cashier, or close it yourself if you have billing access.

**Table colors, at a glance:**

| Color / State | Meaning |
|---|---|
| Free | Nobody seated |
| Ordering | Guests are still choosing / order not yet sent |
| Preparing | Kitchen is cooking |
| Ready | Food is ready to serve |
| Billing | Bill has been generated, awaiting payment |
| Cleaning | Table just vacated, needs to be reset |

**Canceling an item:** tap **Cancel** on the item. If it was already sent to the kitchen, any ingredients already deducted from stock are automatically put back, so you don't need to adjust inventory by hand.

---

## 6. For Kitchen Staff

The kitchen display shows every item currently in progress, grouped by station if your restaurant uses multiple stations (grill, tandoor, dessert, etc.).

- Tap an item once it's started to mark it **Preparing**.
- Tap it again once it's done to mark it **Ready**; this is what tells the waiter it's time to serve.

If a dish will take longer than expected, use the **Kitchen Message** button to send a note straight to the waiter's screen ("Delayed 15 mins") instead of shouting across the restaurant.

---

## 7. Customer Self-Ordering (QR Menu)

Each table has its own printed QR code. When a guest scans it:

- They see your full menu, with photos, veg/non-veg markers, and search.
- They can add items to a cart and place the order directly. It appears on your staff dashboard for approval before it goes to the kitchen.
- Once their order is placed, a small status button appears on their screen. Tapping it shows a live Received → Preparing → Ready → Served timeline, so guests can check progress themselves instead of having to ask a waiter.
- They can tap **Call Waiter** to get a staff member's attention without raising a hand.

**Important:** each table's QR code is unique and secret. A guest can only order onto the table they actually scanned; there is no way to guess or type in a table number to reach a different one.

---

## 8. Inventory Basics

- **Stock** is automatically deducted the moment an item is sent to the kitchen (or at payment time for very simple counter setups).
- **Wastage**: if something is dropped, spoiled, or over-poured, log it under **Inventory → Wastage** so your stock numbers stay accurate.
- **Low stock alerts**: set a threshold per ingredient, and Rasova will flag it once stock drops below that line.
- **Purchase Orders**: create a PO when you're restocking from a supplier; receiving it automatically adds the quantity back to stock.

---

## 9. Reports & End of Day

**Owner Dashboard**: a live view of today's revenue, order count, active tables, and low-stock items, updating automatically through the day.

**Z-Report** (Shifts → Cash Sessions → Export): the official end-of-night report for counting the till. It correctly understands your restaurant's actual business day, so if you're open past midnight, a dinner service that runs into the early hours is still counted as one continuous night, not split across two separate days.

**Other reports** (Reports menu): daily/hourly sales, top-selling items, category and table performance, staff performance, and inventory usage, all filterable by date range and by outlet if you run more than one location. With all outlets shown, the day starts at the hour your outlets share, so Reports, your Dashboard and the Z-Report agree on what "today" is. The hourly sales chart is a smooth line on a laptop or tablet; on a phone it shows a bar for each hour you traded.

---

## 10. When Things Go Wrong

**"Failed" or an error message you don't recognize appears mid-action**: reload the page and try again. Rasova now shows a plain "Your session needs a refresh" message instead of a confusing technical error for exactly this situation.

**A table is stuck showing the wrong status**: this should no longer happen after recent fixes, but if it ever does, canceling and re-adding an item on that table will force it to recalculate correctly.

**The internet goes down**: new orders and cash payments both keep working and will sync automatically once the connection returns; you'll see a banner at the top of the screen showing how many actions are waiting to sync. UPI and card payments are the only things that require a live connection.

**Locked out after too many wrong password attempts**: the login page says when you can try again. Ask your owner or manager to press **Unlock** beside your name on **Setup → Staff** (your password stays the same), or to reset your password there, which also unlocks. An owner locked out of their own account waits until the time shown, or asks Rasova support to unlock it.

**The Rasova Android app** is not offered on rasova.net since 27 Nov 2026. Use Rasova in the phone's browser; printing goes through the print agent on a counter PC (Setup, Printers). On a Rasova box, the app is still on **Connect a device**.

**A printer isn't printing**: open **Setup, Printers**. Each printer's line says when it last printed, or when and why it last failed; press its **Test print**. **The counter PC** card on the same page says when the PC's print agent last collected; "Last seen ... ago" means the PC is off, asleep or signed out of Windows. A browser print popup appears as a fallback if it can't be reached. (On a Rasova box there is no agent: see the next section.)

---

## 11. If Your Restaurant Runs on a Rasova Box

A Rasova box is a small computer in your restaurant that runs all of Rasova by itself, with no internet.

**Opening Rasova:** on any phone, tablet or laptop on the restaurant's Wi-Fi, go to the address on the sticker on the box (like `http://192.168.1.50`). Laptops and iPhones can also use `http://rasova.local`. To open it like an app, without typing the address again, use **Box Health, Connect a device**:
- **Android:** download the Rasova app from the box (the link on that page), open it, tap **Scan QR code** and scan the code on that page.
- **iPhone or iPad:** in Safari, **Share, Add to Home Screen**.
- **The counter PC:** **Download the shortcut** and double-click it; Rasova opens in its own window.

**Your menu:** a box has no AI menu import (it needs the internet). Send Rasova a photo of your menu; Rasova reads it and sends you a **menu file**, which you load on **Menu, Menu file**.

**Updates:** Rasova sends you a pen drive. After closing time, plug it into the box, open **Box Health** and press **Look for an update on the pen drive**, then **Install**. The box checks the update really comes from Rasova, makes a backup first, and goes back by itself if anything goes wrong. Open bills stop it: close them first.

**What isn't there:** guest QR ordering, waiter call and feedback, Zomato and Swiggy orders, Razorpay, WhatsApp bills and emailed reports. They need the internet. Everything else works as described in this manual.

**Printing:** the box prints KOTs, bills and test prints straight to your printers; no app or agent has to be open. If something doesn't print, open **Setup, Printers**: each printer's line says when it last printed, or when and why it last failed. Press that printer's **Test print**. If that doesn't print either, check the printer is on, has paper, and its address on that page is right.

**Box Health** (owners and managers, the **Box Health** card on the Setup page) shows:
- **Licence**: its state and end date, this box's id, and **Add licence file** (owner only) for the file Rasova sends you.
- **Clock**: bills, the business day and liquor hours follow it.
- **Backups**: the box backs itself up every night at 4:30 am to its backup drive. **Back up now** makes one straight away.
- **Disk**, **Printers** (how they're doing, and a way to Setup, Printers) and **Connect a device**.

**Coloured banners at the top of every page** tell you when something needs you:
- *The licence is ending, or has ended*: send Rasova the box id from Box health, then add the file they send. When a licence has ended, bills already open can still be billed and paid; only new orders wait.
- *The clock went back or jumped*: tell Rasova, or set the right time and press **I've set the right time**.
- *Last night's backup failed*: check the backup drive is plugged into the box, then press **Back up now**.
- *The disk is nearly full*: call Rasova.

**Power cuts:** the box switches itself back on and every bill that said "saved" is still there. A small UPS for the box and the Wi-Fi router keeps service going through short cuts.

---

## 12. Glossary

| Term | Meaning |
|---|---|
| **KOT** | Kitchen Order Ticket: the slip sent to the kitchen listing what to cook |
| **QSR** | Quick Service Restaurant: counter-style ordering, no table service |
| **Z-Report** | The official end-of-night report used to count and close the cash register |
| **GST / CGST / SGST** | India's Goods and Services Tax, split into two equal halves on your bill |
| **SAC Code** | The tax code (996331) required on restaurant bills for GST compliance |
| **Business Day** | Your restaurant's actual operating day, which may extend past midnight. It starts at 6 AM unless Rasova has set a later hour for your outlet (ask if you trade past 6 AM) |
| **Cash Session** | The record of a cash register being opened, used, and closed for a shift |
| **Void** | Canceling an item or order after it's been placed |
| **Complimentary** | Marking an item as free (₹0) without discounting the whole order |
| **Rasova box** | A small computer in your restaurant that runs Rasova with no internet |

---

*Questions not covered here? Ask your restaurant's Rasova administrator, or reach out to Rasova support.*
