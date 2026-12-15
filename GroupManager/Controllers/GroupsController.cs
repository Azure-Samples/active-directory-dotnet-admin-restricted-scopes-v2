using GroupManager.Models;
using GroupManager.Utils;
using Microsoft.Identity.Client;
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Security.Claims;
using System.Threading.Tasks;
using System.Web.Mvc;

namespace GroupManager.Controllers
{
	public class GroupsController : Controller
	{
		private readonly GraphDirectoryClient graph;

		public GroupsController() : this(new GraphDirectoryClient()) { }

		internal GroupsController(GraphDirectoryClient graph) { this.graph = graph; }

		// For simplicity, this sample uses an in-memory data store instead of a db.
		private ConcurrentDictionary<string, List<Group>> groupList = new ConcurrentDictionary<string, List<Group>>();

		[Authorize]
		// GET: Group
		public async Task<ActionResult> Index()
		{
			string tenantId = ClaimsPrincipal.Current.FindFirst(Globals.TenantIdClaimType).Value;

			try
			{
				// Group enumeration needs an additional, admin-restricted delegated scope.
				var result = await graph.GetFirstPageAsync<GroupResponse>(Globals.MicrosoftGraphGroupsApi, "group.read.all");
				groupList[tenantId] = result.value;
			}
			catch (MsalUiRequiredException ex)
			{
				if (ex.ErrorCode == "user_null")
				{
					/*
					  If the tokens have expired or become invalid for any reason, ask the user to sign in again.
					  Another cause of this exception is when you restart the app using InMemory cache.
					  It will get wiped out while the user will be authenticated still because of their cookies, requiring the TokenCache to be initialized again
					  through the sign in flow.
					*/
					return new RedirectResult("/Account/SignIn/?redirectUrl=/Groups");
				}
				else if (ex.ErrorCode == "invalid_grant")
				{
					// If we got a token for the basic scopes, but not the admin-restricted scopes,
					// then we need to ask the admin to grant permissions by by connecting their tenant.
					return new RedirectResult("/Account/PermissionsRequired");
				}
				else
					return new RedirectResult("/Error?message=" + ex.Message);
			}
			// Handle unexpected errors.
			catch (Exception ex)
			{
				return new RedirectResult("/Error?message=" + ex.Message);
			}

			ViewBag.TenantId = tenantId;
			return View(groupList[tenantId]);
		}
	}
}