# Engineering Experience Note

## Project and Context

- **Project:** FoodTalab — a full-stack food ordering and delivery platform (customer, vendor, and delivery workflows, live order tracking, and delivery OTP verification).
- **Technology Stack:** MERN stack (Node.js, Express.js, MongoDB, React.js), Socket.IO, Razorpay, Google OAuth, GeoApify. *(Note: FoodTalab is a Node.js/MongoDB backend rather than Python; the underlying state-gating and database persistence lessons transfer directly to this assessment.)*
- **Role:** Sole developer (worked independently).

## Problem

While integrating Razorpay online payments into FoodTalab's order placement flow (`backend/controllers/order.controllers.js`), orders placed with `paymentMethod === "ONLINE"` were initially created in MongoDB without a valid `razorpayOrderId`, which broke downstream payment verification and risked leaving paid/unpaid order state inconsistent.

## Diagnosis

Inspecting the controller code and Razorpay API responses revealed two concrete issues:
1. `instance.orders.create(...)` returns a Promise and uses `id` (not MongoDB-style `_id`) for the created Razorpay order identifier. Reading `razorOrder._id` stored `undefined` in MongoDB.
2. An online order needed to remain `payment: false` until a server-side check (`verifyPayment`) fetched the Razorpay payment and verified `payment.status === "captured"` before marking `order.payment = true`.

## My Contribution & Fix

Working independently, I updated `placeOrder` to `await instance.orders.create(...)` and persist `razorpayOrderId: razorOrder.id` with `payment: false` initially, and implemented `verifyPayment` to fetch the payment by `razorpay_payment_id`, check `payment.status === "captured"`, and only then update `order.payment = true` and `order.razorpayPaymentId` in MongoDB. *(Note: checking `payment.status === "captured"` was the implemented status check, not a claim of comprehensive payment security such as webhook signature verification.)*

## Verification & Lessons Learned

Verified with Razorpay test-mode orders and MongoDB order state inspection. This experience directly shaped the Invoice OCR CLI: never mark a record as accepted until validation checks succeed, and keep raw or uncertain evidence separate from validated financial tables in SQLite.
