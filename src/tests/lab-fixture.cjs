exports.setWindow=async(page,seconds)=>{
  await page.evaluate(()=>{location.hash="#experiments"});
  await page.locator("#experiments-page").waitFor();
  await page.locator('[data-page="settings"]').click();
  await page.locator("#settings-lookahead").fill(String(seconds));
  await page.locator('#settings-form button[type="submit"]').click();
  await page.locator("#settings-message").filter({hasText:"сохранены"}).waitFor();
  await page.locator('[data-page="experiments"]').click();
};
