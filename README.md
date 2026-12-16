# Store apps (optional)
These wrap your hosted MarketForge site as real Android/iOS apps.
1. Edit capacitor.config.json: replace YOUR-DOMAIN-HERE with your deployed domain.
2. `npm install && npx cap add android && npx cap add ios && npx cap sync`
3. Android: `npx cap open android` (Android Studio) > Build > Generate Signed Bundle (Google Play account, USD 25 once).
   iOS: needs a Mac with Xcode: `npx cap open ios` > Archive (Apple Developer account, USD 99/yr). Apple may reject pure website wrappers.
