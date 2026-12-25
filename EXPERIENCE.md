# Engineering Experience Note

## Project and Context

- **Project:** FoodTalab — a full-stack food ordering and delivery platform (customer, vendor, and delivery workflows, live order tracking, and delivery OTP verification).
- **Technology Stack:** MERN stack (Node.js, Express.js, MongoDB, React.js), Socket.IO, Razorpay, Google OAuth, GeoApify. *(Note: FoodTalab is a Node.js/MongoDB backend rather than Python; the underlying database consistency and validation principles transfer directly to this assessment.)*
- **Role:** Sole developer (worked independently).

## Problem

While integrating Razorpay online payments into FoodTalab's order placement flow (`backend/controllers/order.controllers.js`), orders placed with `paymentMethod === "ONLINE"` were being created in MongoDB without a valid `razorpayOrderId`, which broke downstream payment verification and risked leaving paid/unpaid order state inconsistent.

## Diagnosis

Inspecting the controller code and Razorpay API responses revealed two root causes:
1. `instance.orders.create(...)` returns a Promise and uses `id` (not MongoDB-style `_id`) for the created Razorpay order identifier. Reading `razorOrder._id` stored `undefined` in MongoDB.
2. Payment confirmation needed an explicit server-side verification step (`verifyPayment`) checking `payment.status === "captured"` via Razorpay's API before flipping `order.payment = true` in MongoDB.

## My Contribution & Fix

Working independently, I updated `placeOrder` to `await instance.orders.create(...)` and persist `razorpayOrderId: razorOrder.id` with `payment: false` initially, and implemented `verifyPayment` to fetch the payment by `razorpay_payment_id`, verify `payment.status === "captured"`, and only then update `order.payment = true` and `order.razorpayPaymentId` in MongoDB.

## Verification & Lessons Learned

Verified end-to-end with Razorpay test-mode orders (payable amounts converted to integer paise via `payableAmount * 100`) and MongoDB order state inspection. This experience directly shaped the Invoice OCR CLI: never mark a record as accepted until external/validation checks succeed, store money in integer minor units (paise), and keep raw evidence separate from validated financial tables.
