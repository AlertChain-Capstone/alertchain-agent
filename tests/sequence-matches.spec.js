import { expect, test } from '@playwright/test'

test('opens a worked example and inspects the records behind its counts', async ({ page }) => {
  await page.goto('/#/incidents/INC-001')
  const panel = page.getByRole('region', { name: 'Have we seen this sequence before?' })
  await expect(panel.getByText(/No ordered pair/)).toBeVisible()
  await panel.getByRole('button', { name: 'Try a sample sequence' }).click()
  await expect(panel.getByText('2 of 3')).toBeVisible()
  await expect(panel.getByText('1 of 3')).toBeVisible()
  await panel.getByText('View matching sessions (3)').click()
  await panel.getByText('Replay D · Routine').click()
  await expect(panel.getByText(/Replay D-3/)).toBeVisible()
  await panel.getByLabel('Event sequence').selectOption({ label: 'DescribeParameters → GetParameters' })
  await expect(panel.getByText('View matching sessions (4)')).toBeVisible()
  await panel.getByRole('button', { name: 'Back to this incident' }).click()
  await expect(panel.getByText(/No ordered pair/)).toBeVisible()
  await expect(panel.getByText('2 of 3')).toHaveCount(0)
})
