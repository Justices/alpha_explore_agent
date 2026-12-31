import {expect} from '@playwright/test'

export function dropdown(page,name,area=page){
  return area.locator('.el-select').filter({has:page.getByRole('combobox',{name,exact:true})})
}

export async function openOptions(page,name,area=page){
  const input=area.getByRole('combobox',{name,exact:true})
  await expect(input).toBeEnabled()
  // Click the control, since the selection is displayed above the inner input.
  await dropdown(page,name,area).click()
  await expect(input).toHaveAttribute('aria-expanded','true')
  return input
}

export async function choose(page,name,label,area=page){
  const input=await openOptions(page,name,area)
  const list=page.getByRole('listbox',{name,exact:true})
  await list.getByRole('option',{name:label,exact:true}).click()
  await expect(input).toHaveAttribute('aria-expanded','false')
}

// Element Plus keeps the native checkbox at zero size inside its visible label.
// Check visibility on that label and selection/keyboard behavior on the checkbox.
export function checkboxControl(page,name){
  return page.locator('.el-checkbox').filter({has:page.getByRole('checkbox',{name})})
}

export async function checkOption(input){
  await expect(input).toBeEnabled()
  await expect(input).not.toBeChecked()
  await input.press('Space')
  await expect(input).toBeChecked()
}

export async function chooseScope(page,region,delay,universe){
  await choose(page,'Region',region)
  await choose(page,'Delay',delay)
  await choose(page,'Universe',universe)
}

export async function confirmModal(page,{accept=true,assert}={}){
  const dialog=page.locator('.workbench-confirm')
  await expect(dialog).toBeVisible()
  if(assert)await assert(dialog)
  const selector=accept?'.el-message-box__btns .el-button:last-child':'.el-message-box__btns .el-button:first-child'
  await dialog.locator(selector).click()
  await expect(dialog).toBeHidden()
}
